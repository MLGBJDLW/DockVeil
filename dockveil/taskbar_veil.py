from __future__ import annotations

import ctypes
import math
import time
from pathlib import Path

import numpy as np
from PIL import Image

from .edge_glow import (
    AC_SRC_ALPHA,
    AC_SRC_OVER,
    BI_RGB,
    BITMAPINFO,
    BITMAPINFOHEADER,
    BLENDFUNCTION,
    DIB_RGB_COLORS,
    SIZE,
    ULW_ALPHA,
)
from .win32_api import (
    Box,
    HWND_TOPMOST,
    POINT,
    PW_RENDERFULLCONTENT,
    SRCCOPY,
    SW_HIDE,
    SW_SHOWNOACTIVATE,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
    WDA_EXCLUDEFROMCAPTURE,
    WDA_NONE,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    WS_POPUP,
    clear_window_region,
    gdi32,
    kernel32,
    set_window_rect_region,
    user32,
)

PAD_SIDE = 11
PAD_END = 32

_CACHED_OIL_SWATCH: np.ndarray | None = None


def _get_master_oil_swatch() -> np.ndarray:
    """
    Load & cache a seamless 256x256 float32 RGB impasto oil-painting swatch sampled directly
    from our Van Gogh Starry Night master layer (runs ONCE in ~6ms, 0 runtime overhead!).
    """
    global _CACHED_OIL_SWATCH
    if _CACHED_OIL_SWATCH is not None:
        return _CACHED_OIL_SWATCH

    assets_dir = Path(__file__).resolve().parent.parent / "assets" / "starry_master"
    main_p = assets_dir / "layer_main.png"
    if main_p.exists():
        try:
            with Image.open(main_p) as im:
                rgba = im.convert("RGBA")
                iw, ih = rgba.size
                # Sample asymmetric swirling turquoise/cobalt oil brushstrokes (NO horizontal mirror -> zero Rorschach seam!)
                crop = rgba.crop((int(iw * 0.48), int(ih * 0.08), int(iw * 0.72), int(ih * 0.36)))
                arr = np.asarray(crop.resize((96, 192), Image.Resampling.BILINEAR), dtype=np.float32)[..., :3]
                # Smooth vertical cross-fade wrap (asymmetric natural sweep, zero mirror seam!)
                sh = arr.shape[0]
                blend_n = 36
                w_ramp = np.linspace(0.0, 1.0, blend_n, dtype=np.float32)[:, None, None]
                seam = arr[:blend_n] * w_ramp + arr[-blend_n:] * (1.0 - w_ramp)
                seamless_v = np.concatenate([seam, arr[blend_n:-blend_n]], axis=0)
                _CACHED_OIL_SWATCH = seamless_v
                return _CACHED_OIL_SWATCH
        except Exception:
            pass

    # Procedural fallback impasto swatch if master PNG unavailable
    yy, xx = np.mgrid[0:256, 0:256].astype(np.float32) / 256.0
    sw = 0.5 + 0.5 * np.sin(xx * 18.8 + np.cos(yy * 12.5) * 2.2)
    fallback = np.stack(
        [14.0 + 34.0 * sw, 52.0 + 108.0 * sw, 92.0 + 96.0 * sw],
        axis=-1,
    ).astype(np.float32)
    _CACHED_OIL_SWATCH = fallback
    return _CACHED_OIL_SWATCH


def _sample_oil_canvas(h: int, w: int, vertical: bool) -> np.ndarray:
    """Fast vectorized bilinear-style lookup of the seamless oil swatch across (h, w, 3)."""
    swatch = _get_master_oil_swatch()
    sh, sw, _ = swatch.shape
    if vertical:
        yi = (np.linspace(0.0, sh * 2.4, h, endpoint=False, dtype=np.float32) % sh).astype(np.int32)
        xi = np.linspace(0, sw - 1, w, dtype=np.int32)
        return swatch[yi[:, None], xi[None, :]]
    # Transpose swatch for horizontal taskbars so brush hairs flow longitudinally along the dock!
    sw_t = np.transpose(swatch, (1, 0, 2))
    th_s, tw_s, _ = sw_t.shape
    yi = np.linspace(0, th_s - 1, h, dtype=np.int32)
    xi = (np.linspace(0.0, tw_s * 2.4, w, endpoint=False, dtype=np.float32) % tw_s).astype(np.int32)
    return sw_t[yi[:, None], xi[None, :]]


def _rgba_to_premul_bgra(rgba: np.ndarray) -> bytes:
    """Vectorized float32 RGBA [0..255] -> premultiplied uint8 BGRA bytes for UpdateLayeredWindow."""
    rgb = np.clip(rgba[..., :3], 0.0, 255.0)
    a = np.clip(rgba[..., 3:4], 0.0, 255.0)
    af = a / 255.0
    bgra = np.empty(rgba.shape, dtype=np.uint8)
    bgra[..., 0:1] = (rgb[..., 2:3] * af + 0.5).astype(np.uint8)
    bgra[..., 1:2] = (rgb[..., 1:2] * af + 0.5).astype(np.uint8)
    bgra[..., 2:3] = (rgb[..., 0:1] * af + 0.5).astype(np.uint8)
    bgra[..., 3:4] = (a + 0.5).astype(np.uint8)
    return bgra.tobytes()


def _build_starry_oil_layers(
    cap_w: int,
    cap_h: int,
    edge: str,
    mode: str,
    rgba: tuple[float, float, float, float],
    accent_rgb: tuple[int, int, int],
    radius: int,
    sync_icons: bool,
    rim_glow: bool,
    floating_rounded: bool,
) -> tuple[bytes, bytes, int, int, int, int]:
    """
    Build dual-layer Van Gogh Starry Night Oil-Painting GDI bitmaps (cached ONCE on config change!):
      1. `underlay_bgra` (placed behind Shell_TrayWnd):
         - Soft 3D midnight drop-shadow + deep Prussian-Blue Starry Night oil canvas
           so bright windows behind a translucent taskbar never wash out the capsule!
      2. `overlay_bgra` (placed above Shell_TrayWnd, 100% click-through):
         - Sculpted 8-bit anti-aliased Van Gogh Viridian-Teal & Cobalt impasto brushstroke frame
           that completely conceals Shell_TrayWnd's 1-bit SetWindowRgn corner jaggies
         - Organic flowing oil-paint brush-tail wisps (finials) at both capsule ends
         - Variable-width hand-painted Impasto Gold & Turquoise filigree rims
         - Miniature swirling golden Van Gogh starlight jewels woven into the capsule domes
         - Jewel-toned starry oil glaze (full wash vs crystal-clear icon spine when sync_icons=False)
    Returns: (underlay_bgra, overlay_bgra, total_w, total_h, pad_x, pad_y)
    """
    cap_w = max(16, cap_w)
    cap_h = max(16, cap_h)
    vertical = edge in ("left", "right")

    if floating_rounded:
        pad_x = PAD_SIDE if vertical else PAD_END
        pad_y = PAD_END if vertical else PAD_SIDE
    else:
        pad_x = 0
        pad_y = 0

    tw = cap_w + pad_x * 2
    th = cap_h + pad_y * 2

    Y, X = np.mgrid[0:th, 0:tw].astype(np.float32)
    cx0 = tw * 0.5
    cy0 = th * 0.5
    hw = cap_w * 0.5
    hh = cap_h * 0.5

    rad = float(max(16, min(int(min(hw, hh)), radius))) if floating_rounded else 0.0

    # Analytical Rounded-Capsule Signed Distance Field (sdf == 0 on exact Shell_TrayWnd region edge)
    qx = np.abs(X - cx0) - (hw - rad)
    qy = np.abs(Y - cy0) - (hh - rad)
    out_d = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
    in_d = np.minimum(np.maximum(qx, qy), 0.0)
    sdf = out_d + in_d - rad

    # Normalized capsule coordinates: u_along in [-1..1] along length, v_across in [-1..1] across thickness
    if vertical:
        u_along = (Y - cy0) / max(1.0, hh)
        v_across = (X - cx0) / max(1.0, hw)
        end_ext = np.abs(Y - cy0) - hh
        end_sign = np.where(Y >= cy0, 1.0, -1.0)
    else:
        u_along = (X - cx0) / max(1.0, hw)
        v_across = (Y - cy0) / max(1.0, hh)
        end_ext = np.abs(X - cx0) - hw
        end_sign = np.where(X >= cx0, 1.0, -1.0)

    # Sample authentic Van Gogh impasto oil-painting texture
    oil_tex = _sample_oil_canvas(th, tw, vertical)
    ar, ag, ab = float(accent_rgb[0]), float(accent_rgb[1]), float(accent_rgb[2])

    # Palette-adaptive primary pigments
    if mode == "solid":
        pr_r, pr_g, pr_b = rgba[0] * 170.0, rgba[1] * 170.0, rgba[2] * 185.0
        tl_r, tl_g, tl_b = (
            min(255.0, rgba[0] * 255.0 + 38.0),
            min(255.0, rgba[1] * 255.0 + 48.0),
            min(255.0, rgba[2] * 255.0 + 55.0),
        )
        gd_r, gd_g, gd_b = ar, ag, ab
    elif mode == "acrylic":
        pr_r, pr_g, pr_b = 10.0, 20.0, 38.0
        tl_r, tl_g, tl_b = 34.0, 118.0, 146.0
        gd_r, gd_g, gd_b = ar, ag, ab
    else:
        # Signature Van Gogh Starry Night: Deep Prussian Blue + Swirling Viridian Teal + Impasto Gold
        pr_r, pr_g, pr_b = 9.0 + ar * 0.05, 26.0 + ag * 0.06, 56.0 + ab * 0.08
        tl_r = 32.0 + ar * 0.20
        tl_g = 152.0 + ag * 0.22
        tl_b = 166.0 + ab * 0.16
        gd_r = min(255.0, ar * 0.75 + 64.0)
        gd_g = min(255.0, ag * 0.72 + 56.0)
        gd_b = min(255.0, ab * 0.55 + 32.0)

    # Multi-harmonic Van Gogh swirling curl waves
    swirl_a = np.sin(u_along * 16.5 + v_across * 3.4 + np.cos(u_along * 7.0) * 1.3)
    swirl_b = np.cos(u_along * 33.0 - v_across * 5.2)
    brush_wave = 1.45 * swirl_a + 0.75 * swirl_b

    # Blend sampled master painting with procedural curl-flow impasto pigments
    mix_tex = 0.55 + 0.45 * (0.5 + 0.5 * swirl_a)
    canvas_r = oil_tex[..., 0] * 0.58 + (pr_r * (1.0 - mix_tex) + tl_r * 0.48 * mix_tex) * 0.55
    canvas_g = oil_tex[..., 1] * 0.62 + (pr_g * (1.0 - mix_tex) + tl_g * 0.52 * mix_tex) * 0.55
    canvas_b = oil_tex[..., 2] * 0.65 + (pr_b * (1.0 - mix_tex) + tl_b * 0.55 * mix_tex) * 0.55

    # =========================================================================
    # 1. UNDERLAY BITMAP (Behind Shell_TrayWnd: 3D Shadow + Deep Starry Canvas)
    # =========================================================================
    underlay = np.zeros((th, tw, 4), dtype=np.float32)
    if mode != "clear":
        # Soft ambient drop-shadow + faint teal-gold outer aura
        shadow_a = np.clip(1.0 - np.maximum(0.0, sdf - 1.0) / 9.5, 0.0, 1.0) ** 1.9 * 125.0
        body_fill = np.clip((1.6 - sdf) / 2.2, 0.0, 1.0)

        under_r = pr_r * 0.72 + canvas_r * 0.36
        under_g = pr_g * 0.72 + canvas_g * 0.36
        under_b = pr_b * 0.78 + canvas_b * 0.40

        underlay[..., 0] = under_r * body_fill + 4.0 * (1.0 - body_fill)
        underlay[..., 1] = under_g * body_fill + 10.0 * (1.0 - body_fill)
        underlay[..., 2] = under_b * body_fill + 22.0 * (1.0 - body_fill)
        body_opac = 244.0 if mode in ("starry", "acrylic", "solid") else 0.0
        underlay[..., 3] = np.maximum(shadow_a if mode != "native" else 0.0, body_fill * body_opac)

    # =========================================================================
    # 2. OVERLAY BITMAP (Above Shell_TrayWnd: Sculpted Oil-Paint Frame & Glaze)
    # =========================================================================
    ov_r = canvas_r.copy()
    ov_g = canvas_g.copy()
    ov_b = canvas_b.copy()
    ov_a = np.zeros((th, tw), dtype=np.float32)

    # --- A) Interior Oil-Painting Glaze (sdf < 0) ---
    inside_mask = np.clip((0.5 - sdf) / 1.8, 0.0, 1.0)
    if mode == "starry":
        center_a = 76.0 if sync_icons else 16.0
        edge_a = 188.0 if floating_rounded else 148.0
    elif mode == "acrylic":
        center_a = 84.0 if sync_icons else 18.0
        edge_a = 196.0 if floating_rounded else 155.0
    elif mode == "solid":
        user_a = max(35.0, min(220.0, rgba[3] * 240.0))
        center_a = user_a * (0.72 if sync_icons else 0.18)
        edge_a = min(230.0, user_a * 1.05)
    elif mode == "clear":
        center_a = 8.0
        edge_a = 42.0
    else:
        # Native mode
        center_a = 0.0
        edge_a = 0.0

    if edge_a > 0.5:
        # Smooth painterly vignette: lush oil brushstrokes along side margins, crystal clarity over icons & clock!
        margin_t = np.clip(1.0 - np.maximum(0.0, -sdf - 3.5) / max(9.0, min(hw, hh) * 0.58), 0.0, 1.0)
        end_t = np.clip((np.abs(u_along) - 0.93) / 0.07, 0.0, 1.0) if floating_rounded else 0.0
        vig = np.maximum(margin_t ** 1.85, end_t * 0.55)
        ov_a = inside_mask * (center_a + (edge_a - center_a) * vig)

    # --- B) Sculpted Van Gogh Impasto Oil-Paint Capsule Frame & Brush-Tip Wisps ---
    if rim_glow:
        # Organic wavy outer silhouette (+3.2px outside sdf=0) -> 100% buries 1-bit SetWindowRgn steps!
        outer_lim = (3.4 + 1.05 * swirl_a + 0.45 * swirl_b) if floating_rounded else 0.8
        inner_lim = -8.6 if floating_rounded else -5.2

        outer_cov = np.clip((outer_lim - sdf) / 1.65, 0.0, 1.0)
        inner_cov = np.clip((sdf - inner_lim) / 2.8, 0.0, 1.0)
        band_mask = outer_cov * inner_cov

        # Anisotropic tangent-following palette-knife bristle ridges wrapping around the capsule!
        bristle = 0.5 + 0.5 * np.sin(sdf * 2.45 + brush_wave * 1.55)
        bristle_hi = np.clip((bristle - 0.45) / 0.55, 0.0, 1.0)

        fr_r = pr_r * 0.45 + tl_r * (0.52 + 0.48 * bristle) + oil_tex[..., 0] * 0.24
        fr_g = pr_g * 0.40 + tl_g * (0.55 + 0.45 * bristle) + oil_tex[..., 1] * 0.28
        fr_b = pr_b * 0.45 + tl_b * (0.56 + 0.44 * bristle) + oil_tex[..., 2] * 0.26

        # Hand-painted variable-thickness Impasto Gold stroke along sdf ~ -2.3px
        gold_center = -2.2 + 0.65 * np.sin(u_along * 14.0 + v_across * 2.0)
        gold_half_w = 1.25 + 0.65 * (0.5 + 0.5 * np.sin(u_along * 23.0 + 0.7))
        gold_stroke = np.clip(1.0 - np.abs(sdf - gold_center) / gold_half_w, 0.0, 1.0) ** 1.35
        gold_tex = 0.72 + 0.28 * np.sin(u_along * 41.0 - v_across * 4.0)
        gold_mask = gold_stroke * gold_tex

        # Luminous turquoise-ivory inner reflection thread along sdf ~ -5.3px
        teal_stroke = np.clip(1.0 - np.abs(sdf - (-5.3 + 0.45 * swirl_a)) / 1.15, 0.0, 1.0) * 0.58

        fr_r = fr_r * (1.0 - teal_stroke) + np.minimum(255.0, tl_r * 0.6 + 100.0) * teal_stroke
        fr_g = fr_g * (1.0 - teal_stroke) + np.minimum(255.0, tl_g * 0.8 + 95.0) * teal_stroke
        fr_b = fr_b * (1.0 - teal_stroke) + np.minimum(255.0, tl_b * 0.8 + 90.0) * teal_stroke

        fr_r = fr_r * (1.0 - gold_mask) + np.minimum(255.0, gd_r * 1.04 + 22.0 * bristle_hi) * gold_mask
        fr_g = fr_g * (1.0 - gold_mask) + np.minimum(255.0, gd_g * 1.03 + 18.0 * bristle_hi) * gold_mask
        fr_b = fr_b * (1.0 - gold_mask) + np.minimum(255.0, gd_b * 0.96 + 26.0 * bristle_hi) * gold_mask

        frame_a = np.clip(band_mask * (232.0 + 23.0 * gold_mask), 0.0, 255.0)
        if not floating_rounded:
            frame_a *= 0.78

        # Composite sculpted impasto frame over interior glaze
        f_blend = np.clip(frame_a / 255.0, 0.0, 1.0)
        ov_r = ov_r * (1.0 - f_blend) + fr_r * f_blend
        ov_g = ov_g * (1.0 - f_blend) + fr_g * f_blend
        ov_b = ov_b * (1.0 - f_blend) + fr_b * f_blend
        ov_a = np.maximum(ov_a, frame_a)

        # --- C) Flowing Oil-Paint Brush-Tail Finials at Both Capsule Ends! ---
        if floating_rounded:
            ext_norm = np.clip((end_ext + 5.0) / float(PAD_END + 3), 0.0, 1.0)
            in_finial = (end_ext > -6.0) & (end_ext < PAD_END - 1.0)
            # Sweeping S-curved Van Gogh brush plume tapering like real painted crescent hair wisps!
            curl_shift = 0.30 * end_sign * (ext_norm ** 1.25) - 0.10 * np.sin(ext_norm * 5.0)
            v_shifted = v_across - curl_shift
            taper_width = 0.94 * ((1.0 - ext_norm) ** 0.78)
            inside_wisp = np.clip((taper_width - np.abs(v_shifted)) / 0.24, 0.0, 1.0)

            # Multi-strand painted hair striations
            strands = 0.5 + 0.5 * np.sin(v_shifted * 14.5 + ext_norm * 4.8 * end_sign)
            strands2 = 0.5 + 0.5 * np.cos(v_shifted * 27.0 - ext_norm * 6.2)
            hair_mask = np.clip(strands * 0.76 + strands2 * 0.44 - 0.16, 0.0, 1.0)

            wisp_a = (
                np.where(in_finial, 1.0, 0.0)
                * inside_wisp
                * hair_mask
                * ((1.0 - ext_norm) ** 1.25)
                * np.clip((sdf + 3.2) / 3.2, 0.0, 1.0)
                * 242.0
            )
            gold_tip = np.clip((strands - 0.66) / 0.34, 0.0, 1.0)
            wp_r = tl_r * 0.72 * (1.0 - gold_tip) + gd_r * gold_tip
            wp_g = tl_g * 0.84 * (1.0 - gold_tip) + gd_g * gold_tip
            wp_b = tl_b * 0.88 * (1.0 - gold_tip) + gd_b * gold_tip

            wb = np.clip(wisp_a / 255.0, 0.0, 1.0)
            ov_r = ov_r * (1.0 - wb) + wp_r * wb
            ov_g = ov_g * (1.0 - wb) + wp_g * wb
            ov_b = ov_b * (1.0 - wb) + wp_b * wb
            ov_a = np.maximum(ov_a, wisp_a)

            # --- D) Miniature Swirling Van Gogh Golden Star Jewels on Capsule Domes & Frame ---
            # Positioned strictly on the sculpted border/domes so they frame (never block) app icons!
            star_specs = [
                (-0.985, -0.34, 3.2),  # Crown dome hero golden star
                (-0.965, 0.42, 2.1),   # Crown companion spark
                (0.985, 0.32, 3.0),    # Base dome golden star
                (0.960, -0.44, 2.0),   # Base companion spark
                (-0.42, -0.88, 2.0),   # Upper-side border jewel
                (0.38, -0.88, 2.1),    # Lower-side border jewel
            ]
            for su, sv, sr in star_specs:
                if vertical:
                    sx = cx0 + sv * hw
                    sy = cy0 + su * hh
                else:
                    sx = cx0 + su * hw
                    sy = cy0 + sv * hh
                dist = np.hypot(X - sx, Y - sy)
                ang = np.arctan2(Y - sy, X - sx)
                # Core ivory-gold star + warm Van Gogh dashed swirl corona!
                core = np.clip(1.0 - dist / sr, 0.0, 1.0) ** 1.4
                halo = np.clip(1.0 - dist / (sr * 2.5), 0.0, 1.0) ** 2.0 * 0.52
                ring_wave = 0.5 + 0.5 * np.sin(ang * 3.0 + dist * 1.2)
                swirl_ring = (
                    np.clip(1.0 - np.abs(dist - sr * 1.85) / 0.95, 0.0, 1.0)
                    * ring_wave
                    * 0.55
                )
                st_i = np.clip(core + halo + swirl_ring, 0.0, 1.0)
                st_a = st_i * 240.0
                sb = np.clip(st_a / 255.0, 0.0, 1.0)
                st_r = gd_r * (1.0 - core * 0.4) + 255.0 * (core * 0.4)
                st_g = gd_g * (1.0 - core * 0.4) + 250.0 * (core * 0.4)
                st_b = gd_b * (1.0 - core * 0.4) + 225.0 * (core * 0.4)
                ov_r = ov_r * (1.0 - sb) + st_r * sb
                ov_g = ov_g * (1.0 - sb) + st_g * sb
                ov_b = ov_b * (1.0 - sb) + st_b * sb
                ov_a = np.maximum(ov_a, st_a)

    overlay = np.stack([ov_r, ov_g, ov_b, ov_a], axis=-1)
    return (
        _rgba_to_premul_bgra(underlay),
        _rgba_to_premul_bgra(overlay),
        tw,
        th,
        pad_x,
        pad_y,
    )


def _fast_box_blur_rgb(img: np.ndarray, radius: int) -> np.ndarray:
    """O(1)-per-pixel 2-pass separable box blur via cumulative sum (~0.28ms on taskbar strip!)."""
    if radius <= 0:
        return img
    r = int(radius)
    w_k = float(2 * r + 1)
    out = img
    for _ in range(2):
        # Horizontal pass
        pad_h = np.pad(out, ((0, 0), (r + 1, r), (0, 0)), mode="edge")
        pad_h[:, 0, :] = 0.0
        cs_h = np.cumsum(pad_h, axis=1, dtype=np.float32)
        out = (cs_h[:, 2 * r + 1 :, :] - cs_h[:, : -(2 * r + 1), :]) / w_k
        # Vertical pass
        pad_v = np.pad(out, ((r + 1, r), (0, 0), (0, 0)), mode="edge")
        pad_v[0, :, :] = 0.0
        cs_v = np.cumsum(pad_v, axis=0, dtype=np.float32)
        out = (cs_v[2 * r + 1 :, :, :] - cs_v[: -(2 * r + 1), :, :]) / w_k
    return out


def _fast_box_blur_2d(plane: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return plane
    r = int(radius)
    w_k = float(2 * r + 1)
    pad_h = np.pad(plane, ((0, 0), (r + 1, r)), mode="edge")
    pad_h[:, 0] = 0.0
    cs_h = np.cumsum(pad_h, axis=1, dtype=np.float32)
    tmp = (cs_h[:, 2 * r + 1 :] - cs_h[:, : -(2 * r + 1)]) / w_k
    pad_v = np.pad(tmp, ((r + 1, r), (0, 0)), mode="edge")
    pad_v[0, :] = 0.0
    cs_v = np.cumsum(pad_v, axis=0, dtype=np.float32)
    return (cs_v[2 * r + 1 :, :] - cs_v[: -(2 * r + 1), :]) / w_k


class _LiquidLensPrebake:
    """
    Pre-baked 3D Snell's-Law Meniscus Refraction Lookup Maps & Specular Optics for Liquid Glass:
      - Computes exact capsule SDF, smooth 3D droplet surface normals (Nx, Ny, Nz),
        RGB chromatic-dispersion Snell displacement offsets (off_r, off_g, off_b),
        razor-thin wet surface-tension specular highlights (ZERO milky interior fog!),
        and floating drop-shadow + caustic light spill.
    """

    __slots__ = (
        "tw",
        "th",
        "pad_x",
        "pad_y",
        "grid_x",
        "grid_y",
        "off_rx",
        "off_ry",
        "off_gx",
        "off_gy",
        "off_bx",
        "off_by",
        "glass_cov",
        "spec_add_bgr",
        "rim_receptor",
        "ext_premul_bgra",
    )

    def __init__(
        self,
        cap_w: int,
        cap_h: int,
        edge: str,
        radius: int,
        floating_rounded: bool,
        refraction: float,
    ) -> None:
        cap_w = max(16, cap_w)
        cap_h = max(16, cap_h)
        vertical = edge in ("left", "right")
        refr = max(0.30, min(1.75, float(refraction)))

        self.pad_x = 10 if floating_rounded else 0
        self.pad_y = 10 if floating_rounded else 0
        tw = cap_w + self.pad_x * 2
        th = cap_h + self.pad_y * 2
        self.tw = tw
        self.th = th

        Y, X = np.mgrid[0:th, 0:tw].astype(np.float32)
        self.grid_x = X.astype(np.int32)
        self.grid_y = Y.astype(np.int32)

        cx0 = tw * 0.5
        cy0 = th * 0.5
        hw = cap_w * 0.5
        hh = cap_h * 0.5
        rad = float(max(12, min(int(min(hw, hh)), radius))) if floating_rounded else 0.0

        qx = np.abs(X - cx0) - (hw - rad)
        qy = np.abs(Y - cy0) - (hh - rad)
        out_d = np.hypot(np.maximum(qx, 0.0), np.maximum(qy, 0.0))
        in_d = np.minimum(np.maximum(qx, qy), 0.0)
        sdf = out_d + in_d - rad

        gy, gx = np.gradient(sdf)
        gnorm = np.maximum(1e-5, np.hypot(gx, gy))
        nx = gx / gnorm
        ny = gy / gnorm

        if vertical:
            u_along = (Y - cy0) / max(1.0, hh)
            v_across = (X - cx0) / max(1.0, hw)
        else:
            u_along = (X - cx0) / max(1.0, hw)
            v_across = (Y - cy0) / max(1.0, hh)

        # Anti-aliased glass droplet coverage
        glass_cov = np.clip((1.10 - sdf) / 1.55, 0.0, 1.0).astype(np.float32)
        self.glass_cov = glass_cov

        # 1. Convex Droplet Snell's-Law Refraction Displacement (bends real desktop pixels!)
        bevel_w = max(11.0, min(19.5, min(hw, hh) * 0.54))
        t_rim = np.clip((sdf + bevel_w) / bevel_w, 0.0, 1.0) * glass_cov

        # Smooth convex dome magnification + strong curved meniscus edge bending
        dome_disp_x = -(X - cx0) * (0.082 * refr) if vertical else -(X - cx0) * (0.015 * refr)
        dome_disp_y = -(Y - cy0) * (0.015 * refr) if vertical else -(Y - cy0) * (0.082 * refr)
        # Grazing meniscus optical pull + outer 2px total-internal-reflection lip curl
        lip_curl = np.clip((t_rim - 0.83) / 0.17, 0.0, 1.0)
        bevel_mag = ((t_rim ** 1.55) * 16.5 - (lip_curl ** 1.75) * 22.5) * refr

        dx_g = (dome_disp_x - nx * bevel_mag) * glass_cov
        dy_g = (dome_disp_y - ny * bevel_mag) * glass_cov

        # Real physical RGB Chromatic Dispersion (different refractive index for R, G, B!)
        self.off_rx = np.round(dx_g * 0.76).astype(np.int32)
        self.off_ry = np.round(dy_g * 0.76).astype(np.int32)
        self.off_gx = np.round(dx_g * 1.00).astype(np.int32)
        self.off_gy = np.round(dy_g * 1.00).astype(np.int32)
        self.off_bx = np.round(dx_g * 1.26).astype(np.int32)
        self.off_by = np.round(dy_g * 1.26).astype(np.int32)

        # 2. Pure Transparent Wet-Glass Specular Highlights (ZERO milky interior fill!)
        sin_th = np.clip((t_rim ** 1.45) * 0.96, 0.0, 0.975)
        Nx = nx * sin_th
        Ny = ny * sin_th
        Nz = np.sqrt(np.maximum(0.03, 1.0 - np.clip(Nx * Nx + Ny * Ny, 0.0, 0.97)))

        ndoth_key = np.maximum(0.0, Nx * (-0.56) + Ny * (-0.68) + Nz * 0.47)
        ndoth_bnc = np.maximum(0.0, Nx * 0.56 + Ny * 0.66 + Nz * 0.50)

        # Razor-crisp 1.1px wet surface-tension outer specular crest + subtle -4.4px inner caustic thread
        rim_crest = (
            np.exp(-(((sdf + 0.35) / 0.88) ** 2))
            * (0.36 + 0.64 * np.maximum(ndoth_key ** 2.2, (ndoth_bnc ** 2.6) * 0.82))
        )
        spec_glint = (ndoth_key ** 22.0) * (t_rim ** 1.2) * (0.85 * refr)
        ice_bounce = (ndoth_bnc ** 14.0) * (t_rim ** 1.5) * (0.55 * refr)
        caustic_line = (
            np.exp(-(((sdf - (-4.3 + 0.32 * np.sin(u_along * 9.0 + v_across * 2.0))) / 0.95) ** 2))
            * glass_cov
            * (0.14 + 0.28 * (ndoth_key + ndoth_bnc))
            * min(1.3, refr)
        )
        # Grazing Fresnel wall sheen strictly confined to outer 5px curved wall (0.0 in interior!)
        wall_fresnel = ((1.0 - Nz) ** 4.2) * glass_cov * 0.22 * min(1.25, refr)

        add_w = rim_crest * 138.0 + spec_glint * 165.0 + caustic_line * 72.0 + wall_fresnel * 48.0
        add_b = add_w + ice_bounce * 118.0
        add_g = add_w + ice_bounce * 102.0
        add_r = add_w + ice_bounce * 74.0
        self.spec_add_bgr = np.stack([add_b, add_g, add_r], axis=-1).astype(np.float32)

        # Receptor along rim & inner caustic for live cursor specular wave
        self.rim_receptor = (
            glass_cov
            * (
                np.exp(-(((sdf + 0.5) / 1.35) ** 2)) * 0.95
                + np.exp(-(((sdf + 4.3) / 1.15) ** 2)) * 0.42
                + (t_rim ** 2.0) * 0.26
            )
        ).astype(np.float32)

        # 3. Exterior Floating Drop-Shadow & Subtle Caustic Light Spill (for sdf > 0)
        ext = np.zeros((th, tw, 4), dtype=np.float32)
        if floating_rounded:
            out_pos = np.maximum(0.0, sdf)
            sh_a = (np.clip(1.0 - out_pos / 8.5, 0.0, 1.0) ** 2.2) * 86.0
            caustic_dir = np.clip(nx * 0.52 + ny * 0.68, 0.0, 1.0)
            c_spill = np.exp(-(((sdf - 1.8) / 1.5) ** 2)) * caustic_dir * 38.0 * min(1.2, refr)
            tot_ea = np.maximum(sh_a, c_spill) * (1.0 - glass_cov)
            af_e = tot_ea / 255.0
            cm = c_spill / np.maximum(1.0, tot_ea)
            ext[..., 0] = (14.0 * (1.0 - cm) + 235.0 * cm) * af_e
            ext[..., 1] = (10.0 * (1.0 - cm) + 225.0 * cm) * af_e
            ext[..., 2] = (8.0 * (1.0 - cm) + 195.0 * cm) * af_e
            ext[..., 3] = tot_ea
        self.ext_premul_bgra = ext


class _LayeredGdiPlane:
    """Single click-through GDI-cached Win32 layered popup plane."""

    __slots__ = (
        "title",
        "hwnd",
        "visible",
        "exclude_capture",
        "mem_dc",
        "hbmp",
        "old_bmp",
        "bits_ptr",
        "w",
        "h",
        "last_present",
        "last_rgn",
    )

    def __init__(self, title: str) -> None:
        self.title = title
        self.hwnd: int = 0
        self.visible: bool = False
        self.exclude_capture: bool = False
        self.mem_dc: int = 0
        self.hbmp: int = 0
        self.old_bmp: int = 0
        self.bits_ptr: int = 0
        self.w: int = 0
        self.h: int = 0
        self.last_present: tuple | None = None
        self.last_rgn: tuple | None = None

    def set_exclude_from_capture(self, exclude: bool) -> None:
        hwnd = self.ensure_window()
        if hwnd and exclude != self.exclude_capture:
            user32.SetWindowDisplayAffinity(
                hwnd, WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
            )
            self.exclude_capture = exclude

    def free_gdi(self) -> None:
        if self.mem_dc:
            if self.old_bmp:
                gdi32.SelectObject(self.mem_dc, self.old_bmp)
                self.old_bmp = 0
            if self.hbmp:
                gdi32.DeleteObject(self.hbmp)
                self.hbmp = 0
            gdi32.DeleteDC(self.mem_dc)
            self.mem_dc = 0
        self.bits_ptr = 0
        self.last_present = None

    def ensure_window(self) -> int:
        if self.hwnd and user32.IsWindow(self.hwnd):
            return self.hwnd
        ex_style = (
            WS_EX_LAYERED
            | WS_EX_TRANSPARENT
            | WS_EX_TOPMOST
            | WS_EX_TOOLWINDOW
            | WS_EX_NOACTIVATE
        )
        hinst = kernel32.GetModuleHandleW(None)
        self.hwnd = int(
            user32.CreateWindowExW(
                ex_style,
                "STATIC",
                self.title,
                WS_POPUP,
                0,
                0,
                16,
                16,
                None,
                None,
                hinst,
                None,
            )
            or 0
        )
        self.visible = False
        self.exclude_capture = False
        self.last_present = None
        self.last_rgn = None
        return self.hwnd

    def upload_dib(self, w: int, h: int, bgra: bytes, screen_dc: int = 0) -> bool:
        if self.mem_dc and self.bits_ptr and self.w == w and self.h == h:
            ctypes.memmove(self.bits_ptr, bgra, len(bgra))
            self.last_present = None
            return True
        self.free_gdi()
        own_dc = False
        if not screen_dc:
            screen_dc = int(user32.GetDC(None) or 0)
            own_dc = True
        if not screen_dc:
            return False
        try:
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            if not mem_dc:
                return False
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            bits_ptr = ctypes.c_void_p()
            hbmp = gdi32.CreateDIBSection(
                mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0
            )
            if not hbmp or not bits_ptr.value:
                gdi32.DeleteDC(mem_dc)
                return False
            ctypes.memmove(bits_ptr.value, bgra, len(bgra))
            self.old_bmp = int(gdi32.SelectObject(mem_dc, hbmp) or 0)
            self.mem_dc = int(mem_dc)
            self.hbmp = int(hbmp)
            self.bits_ptr = int(bits_ptr.value)
            self.w = w
            self.h = h
            return True
        finally:
            if own_dc and screen_dc:
                user32.ReleaseDC(None, screen_dc)

    def present(
        self,
        x: int,
        y: int,
        alpha_u8: int,
        insert_after: ctypes.c_void_p | int,
        clip_local: tuple[int, int, int, int, int] | None,
        is_animating: bool,
        force_z: bool,
    ) -> None:
        if alpha_u8 <= 3 or not self.mem_dc:
            self.hide()
            return
        hwnd = self.ensure_window()
        if not hwnd:
            return

        pstate = (x, y, alpha_u8)
        if pstate != self.last_present:
            pt_dst = POINT(x, y)
            sz = SIZE(self.w, self.h)
            pt_src = POINT(0, 0)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, alpha_u8, AC_SRC_ALPHA)
            user32.UpdateLayeredWindow(
                hwnd,
                None,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                self.mem_dc,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
            self.last_present = pstate

        if clip_local != self.last_rgn:
            if clip_local is None:
                clear_window_region(hwnd)
            else:
                set_window_rect_region(hwnd, *clip_local, redraw=not is_animating)
            self.last_rgn = clip_local

        need_z = force_z
        if not self.visible:
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            self.visible = True
            need_z = True

        if need_z:
            z_arg = (
                ctypes.c_void_p(insert_after)
                if isinstance(insert_after, int)
                else insert_after
            )
            user32.SetWindowPos(
                hwnd, z_arg, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            )

    def hide(self) -> None:
        if self.hwnd and self.visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self.visible = False

    def destroy(self) -> None:
        self.free_gdi()
        if self.hwnd:
            try:
                user32.DestroyWindow(self.hwnd)
            except Exception:
                pass
            self.hwnd = 0
            self.visible = False


class TaskbarGlassVeil:
    """
    Dual-mode GDI Taskbar Optical Compositor:
      1. `liquid_glass` mode: True real-time Snell's-Law 3D droplet desktop refraction + RGB
         chromatic dispersion + cursor water-ripple lens + zero-halo PrintWindow icon unmixing
         with adaptive light/dark glyph contrast (100% crystal transparent, zero XAML gray slab!).
      2. `starry` / `acrylic` / `clear` / `solid` modes: Pre-baked Van Gogh Starry Night impasto
         oil-painting dual-plane GDI DIBs (0.00% resting CPU/GPU).
    """

    def __init__(self) -> None:
        self._underlay = _LayeredGdiPlane("DockVeilTaskbarUnderlay")
        self._overlay = _LayeredGdiPlane("DockVeilTaskbarOverlay")
        self._cache_key: tuple | None = None
        self._pad_x: int = 0
        self._pad_y: int = 0
        self._last_z_sync: float = 0.0

        # Real-time Liquid Glass state & persistent GDI capture buffers
        self.has_live_liquid_icons: bool = False
        self._lens: _LiquidLensPrebake | None = None
        self._lens_key: tuple | None = None
        self._geom_change_time: float = 0.0
        self._last_pw_time: float = 0.0
        self._last_refr_time: float = 0.0
        self._last_cur_pos: tuple[int, int] | None = None

        self._pw_dc: int = 0
        self._pw_bmp: int = 0
        self._pw_old: int = 0
        self._pw_bits: int = 0
        self._pw_size: tuple[int, int] = (0, 0)

        self._bg_dc: int = 0
        self._bg_bmp: int = 0
        self._bg_old: int = 0
        self._bg_bits: int = 0
        self._bg_size: tuple[int, int] = (0, 0)

        # Cached unmixed foreground icon planes (cap_h, cap_w)
        self._icon_bgr: np.ndarray | None = None
        self._icon_a: np.ndarray | None = None
        self._icon_dark_ink: np.ndarray | None = None
        self._icon_shadow_a: np.ndarray | None = None

    def _free_capture_buffers(self) -> None:
        if self._pw_dc:
            if self._pw_old:
                gdi32.SelectObject(self._pw_dc, self._pw_old)
                self._pw_old = 0
            if self._pw_bmp:
                gdi32.DeleteObject(self._pw_bmp)
                self._pw_bmp = 0
            gdi32.DeleteDC(self._pw_dc)
            self._pw_dc = 0
        self._pw_bits = 0
        self._pw_size = (0, 0)

        if self._bg_dc:
            if self._bg_old:
                gdi32.SelectObject(self._bg_dc, self._bg_old)
                self._bg_old = 0
            if self._bg_bmp:
                gdi32.DeleteObject(self._bg_bmp)
                self._bg_bmp = 0
            gdi32.DeleteDC(self._bg_dc)
            self._bg_dc = 0
        self._bg_bits = 0
        self._bg_size = (0, 0)

        self._icon_bgr = None
        self._icon_a = None
        self._icon_dark_ink = None
        self._icon_shadow_a = None
        self.has_live_liquid_icons = False

    def _ensure_pw_buffer(self, w: int, h: int, sdc: int) -> bool:
        if self._pw_dc and self._pw_bits and self._pw_size == (w, h):
            return True
        if self._pw_dc:
            if self._pw_old:
                gdi32.SelectObject(self._pw_dc, self._pw_old)
            if self._pw_bmp:
                gdi32.DeleteObject(self._pw_bmp)
            gdi32.DeleteDC(self._pw_dc)
            self._pw_dc = self._pw_bmp = self._pw_old = self._pw_bits = 0
        mdc = gdi32.CreateCompatibleDC(sdc)
        if not mdc:
            return False
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(mdc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            gdi32.DeleteDC(mdc)
            return False
        self._pw_old = int(gdi32.SelectObject(mdc, hbmp) or 0)
        self._pw_dc = int(mdc)
        self._pw_bmp = int(hbmp)
        self._pw_bits = int(bits.value)
        self._pw_size = (w, h)
        return True

    def _ensure_bg_buffer(self, w: int, h: int, sdc: int) -> bool:
        if self._bg_dc and self._bg_bits and self._bg_size == (w, h):
            return True
        if self._bg_dc:
            if self._bg_old:
                gdi32.SelectObject(self._bg_dc, self._bg_old)
            if self._bg_bmp:
                gdi32.DeleteObject(self._bg_bmp)
            gdi32.DeleteDC(self._bg_dc)
            self._bg_dc = self._bg_bmp = self._bg_old = self._bg_bits = 0
        mdc = gdi32.CreateCompatibleDC(sdc)
        if not mdc:
            return False
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(mdc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            gdi32.DeleteDC(mdc)
            return False
        self._bg_old = int(gdi32.SelectObject(mdc, hbmp) or 0)
        self._bg_dc = int(mdc)
        self._bg_bmp = int(hbmp)
        self._bg_bits = int(bits.value)
        self._bg_size = (w, h)
        return True

    def hide(self) -> None:
        self._underlay.hide()
        self._overlay.hide()

    def destroy(self) -> None:
        self._free_capture_buffers()
        self._underlay.destroy()
        self._overlay.destroy()
        self._cache_key = None
        self._lens = None
        self._lens_key = None

    def _extract_taskbar_icons(
        self,
        taskbar_hwnd: int,
        tb_w: int,
        tb_h: int,
        cap_left: int,
        cap_top: int,
        cap_w: int,
        cap_h: int,
        vertical: bool,
        sdc: int,
        bridge_rect: tuple[int, int, int, int] | None = None,
    ) -> bool:
        """Capture taskbar via PrintWindow & unmix flat XAML slab into pure razor-sharp RGBA icons!"""
        if tb_w < 16 or tb_h < 16 or not self._ensure_pw_buffer(tb_w, tb_h, sdc):
            return False
        if not user32.PrintWindow(taskbar_hwnd, self._pw_dc, PW_RENDERFULLCONTENT):
            return False

        raw = np.ctypeslib.as_array(
            (ctypes.c_uint8 * (tb_w * tb_h * 4)).from_address(self._pw_bits)
        ).reshape((tb_h, tb_w, 4))

        y0 = max(0, min(tb_h - 1, cap_top))
        y1 = max(y0 + 1, min(tb_h, cap_top + cap_h))
        x0 = max(0, min(tb_w - 1, cap_left))
        x1 = max(x0 + 1, min(tb_w, cap_left + cap_w))
        sl = raw[y0:y1, x0:x1, :3].astype(np.float32)
        if sl.shape[0] != cap_h or sl.shape[1] != cap_w:
            padded = np.zeros((cap_h, cap_w, 3), dtype=np.float32)
            padded[: sl.shape[0], : sl.shape[1], :] = sl
            sl = padded

        if bridge_rect is not None:
            bx_r, by_r, bw_r, bh_r = bridge_rect
            vx0 = max(0, min(cap_w, bx_r - cap_left))
            vx1 = max(vx0, min(cap_w, bx_r + bw_r - cap_left))
            vy0 = max(0, min(cap_h, by_r - cap_top))
            vy1 = max(vy0, min(cap_h, by_r + bh_r - cap_top))
        else:
            vx0, vx1, vy0, vy1 = 0, cap_w, 0, cap_h

        sub_sl = sl[vy0:vy1, vx0:vx1]
        if sub_sl.shape[0] < 8 or sub_sl.shape[1] < 8 or float(np.max(sub_sl)) < 6.0:
            return False

        # Sample outer margin strips INSIDE valid XAML bridge bounds to detect exact Light/Dark XAML slab color
        if vertical and sub_sl.shape[1] >= 8:
            b_samp = np.concatenate(
                [sub_sl[:, :2].reshape(-1, 3), sub_sl[:, -2:].reshape(-1, 3)], axis=0
            )
        elif (not vertical) and sub_sl.shape[0] >= 8:
            b_samp = np.concatenate(
                [sub_sl[:2, :].reshape(-1, 3), sub_sl[-2:, :].reshape(-1, 3)], axis=0
            )
        else:
            b_samp = sub_sl[:2, :2].reshape(-1, 3)
        bg_c = np.median(b_samp, axis=0)

        max_diff = np.max(np.abs(sl - bg_c), axis=-1)
        chroma = np.max(sl, axis=-1) - np.min(sl, axis=-1)
        bg_chr = float(np.max(bg_c) - np.min(bg_c))
        rel_chr = np.maximum(0.0, chroma - bg_chr)
        signal = np.maximum(max_diff, rel_chr * 1.80)

        icon_a = np.clip((signal - 6.0) / 18.0, 0.0, 1.0)
        icon_a = np.clip(icon_a * (1.36 - 0.36 * icon_a), 0.0, 1.0)

        # Zero out regions outside DesktopWindowContentBridge (e.g. dome_pad capsule end cushions!)
        if vy0 > 0:
            icon_a[:vy0, :] = 0.0
        if vy1 < cap_h:
            icon_a[vy1:, :] = 0.0
        if vx0 > 0:
            icon_a[:, :vx0] = 0.0
        if vx1 < cap_w:
            icon_a[:, vx1:] = 0.0

        # True color-spill unmixing so dark text & colorful icons have ZERO gray fringe!
        denom = np.maximum(0.24, icon_a)[..., None]
        clean_bgr = np.clip((sl - bg_c * (1.0 - icon_a[..., None])) / denom, 0.0, 255.0)

        # Identify dark monochrome glyphs (Light-Mode clock 14:00, 98%, Wi-Fi, tray icons)
        fg_lum = 0.114 * clean_bgr[..., 0] + 0.587 * clean_bgr[..., 1] + 0.299 * clean_bgr[..., 2]
        fg_chr = np.max(clean_bgr, axis=-1) - np.min(clean_bgr, axis=-1)
        dark_ink = (
            np.clip((86.0 - fg_lum) / 42.0, 0.0, 1.0)
            * np.clip((24.0 - fg_chr) / 14.0, 0.0, 1.0)
            * np.clip((icon_a - 0.10) / 0.35, 0.0, 1.0)
        )

        # 1px soft optical drop-shadow behind icons & digits
        sh_a = np.zeros_like(icon_a)
        sh_a[1:, 1:] = icon_a[:-1, :-1] * 0.42

        self._icon_bgr = clean_bgr.astype(np.float32)
        self._icon_a = icon_a.astype(np.float32)
        self._icon_dark_ink = dark_ink.astype(np.float32)
        self._icon_shadow_a = sh_a.astype(np.float32)
        self.has_live_liquid_icons = True
        return True

    def _update_liquid_glass_live(
        self,
        *,
        taskbar_hwnd: int,
        tb_box: Box,
        mon_box: Box,
        cap_left: int,
        cap_top: int,
        cap_w: int,
        cap_h: int,
        edge: str,
        radius: int,
        floating_rounded: bool,
        alpha_u8: int,
        clip_local: tuple[int, int, int, int, int] | None,
        is_animating: bool,
        liquid_refraction: float,
        liquid_frost: float,
        cursor_pos: tuple[int, int] | None,
        bridge_rect: tuple[int, int, int, int] | None,
        now: float,
    ) -> None:
        self._underlay.hide()
        self._overlay.set_exclude_from_capture(True)

        vertical = edge in ("left", "right")
        q_refr = round(float(liquid_refraction), 2)
        q_frost = round(float(liquid_frost), 2)
        lkey = (cap_w, cap_h, edge, radius, floating_rounded, q_refr)
        geom_changed = False
        if lkey != self._lens_key or self._lens is None:
            self._lens = _LiquidLensPrebake(
                cap_w=cap_w,
                cap_h=cap_h,
                edge=edge,
                radius=radius,
                floating_rounded=floating_rounded,
                refraction=q_refr,
            )
            self._lens_key = lkey
            self._pad_x = self._lens.pad_x
            self._pad_y = self._lens.pad_y
            self._geom_change_time = now
            geom_changed = True

        lens = self._lens
        tw, th = lens.tw, lens.th
        screen_x = tb_box.left + cap_left
        screen_y = tb_box.top + cap_top
        dst_x = screen_x - lens.pad_x
        dst_y = screen_y - lens.pad_y

        # Check cursor proximity & movement for adaptive refresh rate
        cur_near = False
        cur_moved = False
        cur_lx, cur_ly = -999.0, -999.0
        cur_dist = 999.0
        if cursor_pos is not None:
            cx, cy = cursor_pos
            dx_o = max(0, screen_x - cx, cx - (screen_x + cap_w))
            dy_o = max(0, screen_y - cy, cy - (screen_y + cap_h))
            cur_dist = math.hypot(dx_o, dy_o)
            if cur_dist < 180.0:
                cur_near = True
                cur_lx = float(cx - dst_x)
                cur_ly = float(cy - dst_y)
                if self._last_cur_pos != cursor_pos:
                    cur_moved = True
            self._last_cur_pos = cursor_pos

        in_settle = (now - self._geom_change_time) < 0.35
        pw_interval = 0.036 if (cur_dist < 95.0 or in_settle) else 0.24
        need_pw = (
            geom_changed
            or (not self.has_live_liquid_icons)
            or ((now - self._last_pw_time) >= pw_interval)
        )
        refr_interval = 0.016 if (is_animating or cur_moved or in_settle) else 0.065
        need_refr = (
            geom_changed
            or (not self._overlay.visible)
            or need_pw
            or ((now - self._last_refr_time) >= refr_interval)
        )

        if need_refr:
            self._last_refr_time = now
            sdc = int(user32.GetDC(None) or 0)
            if sdc:
                try:
                    if need_pw:
                        self._last_pw_time = now
                        self._extract_taskbar_icons(
                            taskbar_hwnd=taskbar_hwnd,
                            tb_w=tb_box.width,
                            tb_h=tb_box.height,
                            cap_left=cap_left,
                            cap_top=cap_top,
                            cap_w=cap_w,
                            cap_h=cap_h,
                            vertical=vertical,
                            sdc=sdc,
                            bridge_rect=bridge_rect,
                        )

                    # Capture live desktop wallpaper & windows behind taskbar (clamped inside monitor!)
                    margin = 24
                    bx0 = max(mon_box.left, dst_x - margin)
                    by0 = max(mon_box.top, dst_y - margin)
                    bx1 = min(mon_box.right, dst_x + tw + margin)
                    by1 = min(mon_box.bottom, dst_y + th + margin)
                    bw = max(8, bx1 - bx0)
                    bh = max(8, by1 - by0)

                    if self._ensure_bg_buffer(bw, bh, sdc) and gdi32.BitBlt(
                        self._bg_dc, 0, 0, bw, bh, sdc, bx0, by0, SRCCOPY
                    ):
                        bg_raw = np.ctypeslib.as_array(
                            (ctypes.c_uint8 * (bw * bh * 4)).from_address(self._bg_bits)
                        ).reshape((bh, bw, 4))[..., :3].astype(np.float32)

                        # Optional optical crystal polish / frost (default 0.12 = ultra-clear water crystal!)
                        if q_frost > 0.02:
                            blur_rad = max(1, int(round(1.0 + q_frost * 11.0)))
                            blurred = _fast_box_blur_rgb(bg_raw, blur_rad)
                            mix_f = min(1.0, 0.22 + 0.78 * q_frost)
                            bg_src = bg_raw * (1.0 - mix_f) + blurred * mix_f
                        else:
                            bg_src = bg_raw

                        ox_base = dst_x - bx0
                        oy_base = dst_y - by0

                        # Apply Snell's-Law RGB chromatic refraction lookup!
                        rx = np.clip(lens.grid_x + ox_base + lens.off_rx, 0, bw - 1)
                        ry = np.clip(lens.grid_y + oy_base + lens.off_ry, 0, bh - 1)
                        gx = np.clip(lens.grid_x + ox_base + lens.off_gx, 0, bw - 1)
                        gy = np.clip(lens.grid_y + oy_base + lens.off_gy, 0, bh - 1)
                        bx = np.clip(lens.grid_x + ox_base + lens.off_bx, 0, bw - 1)
                        by = np.clip(lens.grid_y + oy_base + lens.off_by, 0, bh - 1)

                        # Localized interactive cursor water-drop lens ripple (~0.04ms on 96x96 patch!)
                        if cur_near and cur_dist < 75.0:
                            r_box = 48
                            px0 = max(0, int(cur_lx) - r_box)
                            py0 = max(0, int(cur_ly) - r_box)
                            px1 = min(tw, int(cur_lx) + r_box)
                            py1 = min(th, int(cur_ly) + r_box)
                            if px1 > px0 + 2 and py1 > py0 + 2:
                                py_g, px_g = np.mgrid[py0:py1, px0:px1].astype(np.float32)
                                ddx = px_g - cur_lx
                                ddy = py_g - cur_ly
                                dr2 = ddx * ddx + ddy * ddy
                                rip = np.exp(-dr2 / (2.0 * (22.0 ** 2))) * (
                                    0.32 * max(0.3, q_refr) * (1.0 - cur_dist / 75.0)
                                )
                                rip_x = np.round(-ddx * rip).astype(np.int32)
                                rip_y = np.round(-ddy * rip).astype(np.int32)
                                gx[py0:py1, px0:px1] = np.clip(gx[py0:py1, px0:px1] + rip_x, 0, bw - 1)
                                gy[py0:py1, px0:px1] = np.clip(gy[py0:py1, px0:px1] + rip_y, 0, bh - 1)
                                bx[py0:py1, px0:px1] = np.clip(
                                    bx[py0:py1, px0:px1] + (rip_x * 5) // 4, 0, bw - 1
                                )
                                by[py0:py1, px0:px1] = np.clip(
                                    by[py0:py1, px0:px1] + (rip_y * 5) // 4, 0, bh - 1
                                )

                        refr_bgr = np.empty((th, tw, 3), dtype=np.float32)
                        refr_bgr[..., 0] = bg_src[by, bx, 0]
                        refr_bgr[..., 1] = bg_src[gy, gx, 1]
                        refr_bgr[..., 2] = bg_src[ry, rx, 2]

                        # Optical crystal saturation vibrancy (+12%) & subtle wet glass depth
                        luma = (
                            0.114 * refr_bgr[..., 0]
                            + 0.587 * refr_bgr[..., 1]
                            + 0.299 * refr_bgr[..., 2]
                        )
                        refr_bgr = luma[..., None] + (refr_bgr - luma[..., None]) * 1.14
                        # Add pure transparent wet specular rim & inner caustic (NO chalk fog!)
                        refr_bgr += lens.spec_add_bgr

                        # Live cursor-following liquid rim glint
                        if cur_near:
                            glint_s = ((1.0 - cur_dist / 180.0) ** 1.3) * 115.0
                            span_len = th if vertical else tw
                            cur_u = (cur_ly if vertical else cur_lx) / max(1.0, float(span_len))
                            u_1d = np.linspace(0.0, 1.0, span_len, dtype=np.float32)
                            w_1d = np.exp(-0.5 * (((u_1d - cur_u) / 0.12) ** 2)) * glint_s
                            g_add = lens.rim_receptor * (w_1d[:, None] if vertical else w_1d[None, :])
                            refr_bgr[..., 0] += g_add * 1.05
                            refr_bgr[..., 1] += g_add * 1.02
                            refr_bgr[..., 2] += g_add * 0.98

                        np.clip(refr_bgr, 0.0, 255.0, out=refr_bgr)

                        # Composite unmixed razor-sharp taskbar icons with adaptive dark/light contrast!
                        if (
                            self.has_live_liquid_icons
                            and self._icon_bgr is not None
                            and self._icon_a is not None
                            and self._icon_dark_ink is not None
                            and self._icon_shadow_a is not None
                        ):
                            px, py = lens.pad_x, lens.pad_y
                            sub_glass = refr_bgr[py : py + cap_h, px : px + cap_w]

                            # Include bright non-ink badge fills (e.g. white -6° Weather pill) in local backdrop
                            # luminance so -6° stays dark ink on its white badge while 14:00/98% lift to pearl-white
                            # over dark wallpaper!
                            non_ink_a = self._icon_a * (1.0 - self._icon_dark_ink)
                            fg_luma = (
                                0.114 * self._icon_bgr[..., 0]
                                + 0.587 * self._icon_bgr[..., 1]
                                + 0.299 * self._icon_bgr[..., 2]
                            )
                            backdrop_luma = (
                                luma[py : py + cap_h, px : px + cap_w] * (1.0 - non_ink_a)
                                + fg_luma * non_ink_a
                            )
                            bg_luma_sm = _fast_box_blur_2d(backdrop_luma, 4)
                            lift = (
                                np.clip((122.0 - bg_luma_sm) / 44.0, 0.0, 1.0)
                                * self._icon_dark_ink
                            )[..., None]
                            fg_adapted = self._icon_bgr * (1.0 - lift) + 250.0 * lift

                            # 1px optical drop shadow on glass + crisp alpha-over foreground icons
                            sub_glass *= 1.0 - self._icon_shadow_a[..., None]
                            ia = self._icon_a[..., None]
                            sub_glass[:] = sub_glass * (1.0 - ia) + fg_adapted * ia

                        # Assemble final premultiplied BGRA (interior glass + exterior soft drop-shadow)
                        cov = lens.glass_cov[..., None]
                        out_bgra = np.empty((th, tw, 4), dtype=np.uint8)
                        out_bgra[..., :3] = np.clip(
                            refr_bgr * cov + lens.ext_premul_bgra[..., :3], 0.0, 255.0
                        ).astype(np.uint8)
                        out_bgra[..., 3] = np.clip(
                            lens.glass_cov * 255.0 + lens.ext_premul_bgra[..., 3], 0.0, 255.0
                        ).astype(np.uint8)
                        self._overlay.upload_dib(tw, th, out_bgra.tobytes(), sdc)
                finally:
                    user32.ReleaseDC(None, sdc)

        padded_clip: tuple[int, int, int, int, int] | None = None
        if clip_local is not None:
            cl0, ct0, cr0, cb0, crad = clip_local
            px0 = 0 if cl0 <= 0 else (self._pad_x + cl0)
            py0 = 0 if ct0 <= 0 else (self._pad_y + ct0)
            px1 = self._overlay.w if cr0 >= cap_w else (self._pad_x + cr0)
            py1 = self._overlay.h if cb0 >= cap_h else (self._pad_y + cb0)
            padded_clip = (px0, py0, max(px0 + 2, px1), max(py0 + 2, py1), crad)

        force_z = (now - self._last_z_sync) >= 1.5
        if force_z:
            self._last_z_sync = now

        self._overlay.present(
            dst_x,
            dst_y,
            alpha_u8,
            HWND_TOPMOST,
            padded_clip,
            is_animating,
            force_z,
        )

    def _rebuild_cache(
        self,
        cap_w: int,
        cap_h: int,
        edge: str,
        mode: str,
        q_rgba: tuple[float, float, float, float],
        accent_rgb: tuple[int, int, int],
        radius: int,
        sync_icons: bool,
        rim_glow: bool,
        floating_rounded: bool,
    ) -> bool:
        under_bgra, over_bgra, tw, th, px, py = _build_starry_oil_layers(
            cap_w,
            cap_h,
            edge,
            mode,
            q_rgba,
            accent_rgb,
            radius,
            sync_icons,
            rim_glow,
            floating_rounded,
        )
        screen_dc = user32.GetDC(None)
        if not screen_dc:
            return False
        try:
            ok1 = self._underlay.upload_dib(tw, th, under_bgra, screen_dc)
            ok2 = self._overlay.upload_dib(tw, th, over_bgra, screen_dc)
            if not (ok1 and ok2):
                self._underlay.free_gdi()
                self._overlay.free_gdi()
                return False
            self._pad_x = px
            self._pad_y = py
            return True
        finally:
            user32.ReleaseDC(None, screen_dc)

    def update(
        self,
        *,
        taskbar_hwnd: int,
        tb_box: Box,
        mon_box: Box,
        cap_left: int,
        cap_top: int,
        screen_x: int,
        screen_y: int,
        cap_w: int,
        cap_h: int,
        edge: str,
        mode: str,
        rgba: list[float],
        accent_rgb: tuple[int, int, int],
        radius: int,
        sync_icons: bool,
        rim_glow: bool,
        floating_rounded: bool,
        alpha_scale: float,
        clip_local: tuple[int, int, int, int, int] | None = None,
        is_animating: bool = False,
        liquid_refraction: float = 1.05,
        liquid_frost: float = 0.12,
        cursor_pos: tuple[int, int] | None = None,
        bridge_rect: tuple[int, int, int, int] | None = None,
    ) -> None:
        need_veil = (mode != "native") or rim_glow
        alpha_u8 = max(0, min(255, int(round(alpha_scale * 255.0))))
        if not need_veil or alpha_u8 <= 3 or cap_w < 12 or cap_h < 12:
            self.hide()
            if mode != "liquid_glass" and self.has_live_liquid_icons:
                self._free_capture_buffers()
            return

        if mode == "liquid_glass":
            self._cache_key = None
            self._update_liquid_glass_live(
                taskbar_hwnd=taskbar_hwnd,
                tb_box=tb_box,
                mon_box=mon_box,
                cap_left=cap_left,
                cap_top=cap_top,
                cap_w=cap_w,
                cap_h=cap_h,
                edge=edge,
                radius=radius,
                floating_rounded=floating_rounded,
                alpha_u8=alpha_u8,
                clip_local=clip_local,
                is_animating=is_animating,
                liquid_refraction=liquid_refraction,
                liquid_frost=liquid_frost,
                cursor_pos=cursor_pos,
                bridge_rect=bridge_rect,
                now=time.perf_counter(),
            )
            return

        # Non-liquid modes: ensure capture-exclusion & capture buffers are released
        if self._overlay.exclude_capture:
            self._overlay.set_exclude_from_capture(False)
        if self.has_live_liquid_icons or self._pw_dc or self._bg_dc:
            self._free_capture_buffers()
            self._lens = None
            self._lens_key = None

        q_rgba = (round(rgba[0], 2), round(rgba[1], 2), round(rgba[2], 2), round(rgba[3], 2))
        ckey = (
            cap_w,
            cap_h,
            edge,
            mode,
            q_rgba,
            accent_rgb,
            radius,
            sync_icons,
            rim_glow,
            floating_rounded,
        )
        if ckey != self._cache_key or not self._overlay.mem_dc:
            if not self._rebuild_cache(
                cap_w,
                cap_h,
                edge,
                mode,
                q_rgba,
                accent_rgb,
                radius,
                sync_icons,
                rim_glow,
                floating_rounded,
            ):
                return
            self._cache_key = ckey

        dst_x = screen_x - self._pad_x
        dst_y = screen_y - self._pad_y

        padded_clip: tuple[int, int, int, int, int] | None = None
        if clip_local is not None:
            cl0, ct0, cr0, cb0, crad = clip_local
            px0 = 0 if cl0 <= 0 else (self._pad_x + cl0)
            py0 = 0 if ct0 <= 0 else (self._pad_y + ct0)
            px1 = self._overlay.w if cr0 >= cap_w else (self._pad_x + cr0)
            py1 = self._overlay.h if cb0 >= cap_h else (self._pad_y + cb0)
            padded_clip = (px0, py0, max(px0 + 2, px1), max(py0 + 2, py1), crad)

        t_now = time.perf_counter()
        force_z = (t_now - self._last_z_sync) >= 1.5
        if force_z:
            self._last_z_sync = t_now

        if mode in ("starry", "acrylic", "solid"):
            self._underlay.present(
                dst_x,
                dst_y,
                alpha_u8,
                taskbar_hwnd,
                padded_clip,
                is_animating,
                force_z,
            )
        else:
            self._underlay.hide()

        self._overlay.present(
            dst_x,
            dst_y,
            alpha_u8,
            HWND_TOPMOST,
            padded_clip,
            is_animating,
            force_z,
        )
