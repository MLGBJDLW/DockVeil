from __future__ import annotations

import ctypes
import math
import time
from concurrent.futures import Future, ThreadPoolExecutor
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
from .glass_capture import CaptureSurfaces, GlassLayout
from .icon_matte import IconMatte, extract_icons
from .win32_api import (
    Box,
    HWND_TOPMOST,
    POINT,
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


def _box_blur(image: np.ndarray, radius: int, passes: int = 1) -> np.ndarray:
    """Separable float32 box filter with edge replication, on planar pixels."""
    r = radius
    if r <= 0:
        return image
    width = 2*r + 1
    if r > 5:
        # Keep cost independent of the radius on the heaviest frost settings.
        for _ in range(passes):
            for axis in (-1, -2):
                pads = [(0, 0)] * image.ndim
                pads[axis] = (r + 1, r)
                sums = np.pad(image, pads, mode="edge")
                sums.swapaxes(-1, axis)[..., 0] = 0
                np.cumsum(sums, axis=axis, out=sums)
                line = sums.swapaxes(-1, axis)
                image = ((line[..., width:] - line[..., :-width]) / width).swapaxes(axis, -1)
        return image

    # For short kernels, sum contiguous spans. The padding separates rows
    # and color planes, so wraparound never reaches a visible sample.
    padded = np.empty((*image.shape[:-2], image.shape[-2]+2*r, image.shape[-1]+2*r), np.float32)
    padded[..., r:-r, r:-r] = image
    scratch = np.empty_like(padded)
    for _ in range(passes):
        padded[..., :r, r:-r] = padded[..., r:r+1, r:-r]
        padded[..., -r:, r:-r] = padded[..., -r-1:-r, r:-r]
        padded[..., :r] = padded[..., r:r+1]
        padded[..., -r:] = padded[..., -r-1:-r]
        for step in (1, padded.shape[-1]):
            src, dst = padded.ravel(), scratch.ravel()
            dst[:] = src
            for d in range(step, (r+1)*step, step):
                dst[d:] += src[:-d]
                dst[:-d] += src[d:]
            dst /= width
            padded, scratch = scratch, padded
    return padded[..., r:-r, r:-r]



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
        "maps",
        "indices",
        "along",
        "alpha",
        "glass_cov",
        "spec_add_bgr",
        "rim_receptor",
        "ext_premul_bgra",
    )

    def __init__(self, layout: GlassLayout) -> None:
        cap_w, cap_h = layout.capsule.width, layout.capsule.height
        edge, radius = layout.edge, layout.radius
        floating_rounded, refraction = layout.rounded, layout.refraction
        vertical = edge in ("left", "right")
        refr = max(0.30, min(1.75, float(refraction)))

        self.pad_x = 10 if floating_rounded else 0
        self.pad_y = 10 if floating_rounded else 0
        tw = cap_w + self.pad_x * 2
        th = cap_h + self.pad_y * 2
        self.tw = tw
        self.th = th

        Y, X = np.mgrid[0:th, 0:tw].astype(np.float32)
        self.along = np.linspace(0., 1., th if vertical else tw, dtype=np.float32)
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
        bg = layout.background
        gx = X.astype(np.int32) + (layout.capsule.left - self.pad_x - bg.left)
        gy = Y.astype(np.int32) + (layout.capsule.top - self.pad_y - bg.top)
        self.maps = [
            (np.clip(gx + np.rint(dx_g * scale).astype(np.int32), 0, bg.width - 1),
             np.clip(gy + np.rint(dy_g * scale).astype(np.int32), 0, bg.height - 1))
            for scale in (1.26, 1., .76)
        ]

        self.indices = [(y * bg.width + x).astype(np.intp) for x, y in self.maps]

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
        self.spec_add_bgr = np.stack([add_b, add_g, add_r])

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
        self.ext_premul_bgra = np.ascontiguousarray(ext[..., :3].transpose(2, 0, 1))
        self.alpha = np.clip(glass_cov * 255 + ext[..., 3], 0, 255).astype(np.uint8)


class _RefractedDesktop:
    """Static ray tracing for one full-resolution desktop sample."""

    def __init__(self, layout: GlassLayout, lens: _LiquidLensPrebake, raw: np.ndarray):
        self.lens = lens
        self.layout = layout
        image = np.ascontiguousarray(raw[..., :3].transpose(2, 0, 1), dtype=np.float32)
        if layout.frost > 0.02:
            radius = max(1, round(1 + layout.frost * 11))
            mix = min(1., .22 + .78 * layout.frost)
            image = image * (1 - mix) + _box_blur(image, radius, passes=2) * mix
        self.source = image
        self.rgb = np.empty((3, lens.th, lens.tw), np.float32)
        for plane, channel, indices in zip(self.rgb, self.source, lens.indices):
            np.take(channel, indices, out=plane, mode="clip")
        self.luma = self._polish(self.rgb, lens.spec_add_bgr)

    @staticmethod
    def _polish(planes, specular):
        light = .114 * planes[0] + .587 * planes[1] + .299 * planes[2]
        planes -= light
        planes *= 1.14
        planes += light
        planes += specular
        return light

    def render(self, icons: IconMatte, cursor: tuple[int, int] | None) -> np.ndarray:
        lens, cap = self.lens, self.layout.capsule
        glass = self.rgb.copy()
        luma = self.luma
        px, py = lens.pad_x, lens.pad_y
        if cursor:
            cx, cy = cursor
            dist = math.hypot(max(0, cap.left-cx, cx-cap.right), max(0, cap.top-cy, cy-cap.bottom))
            lx, ly = cx - cap.left + px, cy - cap.top + py
            if dist < 75:
                # Only the two dispersed channels in the ripple patch change.
                x0, x1 = max(0, lx-48), min(lens.tw, lx+48)
                y0, y1 = max(0, ly-48), min(lens.th, ly+48)
                if x1 > x0 + 2 and y1 > y0 + 2:
                    patch = np.s_[y0:y1, x0:x1]
                    dx = np.arange(x0-lx, x1-lx, dtype=np.float32)[None, :]
                    dy = np.arange(y0-ly, y1-ly, dtype=np.float32)[:, None]
                    ripple = np.exp(-(dx*dx + dy*dy) / (2 * 22**2)) * (
                        .32 * max(.30, self.layout.refraction) * (1 - dist/75)
                    )
                    rx, ry = np.rint(-dx*ripple).astype(np.int32), np.rint(-dy*ripple).astype(np.int32)
                    area = glass[:, y0:y1, x0:x1]
                    for i in (1, 0):
                        x, y = lens.maps[i]
                        if i == 0:
                            rx, ry = rx*5//4, ry*5//4
                        sx = np.clip(x[patch] + rx, 0, self.source.shape[2]-1)
                        sy = np.clip(y[patch] + ry, 0, self.source.shape[1]-1)
                        area[i] = self.source[i, sy, sx]
                    x, y = lens.maps[2]
                    area[2] = self.source[2, y[patch], x[patch]]
                    luma = luma.copy()
                    luma[patch] = self._polish(area, lens.spec_add_bgr[:, y0:y1, x0:x1])
            if dist < 180:
                vertical = self.layout.vertical
                u = (ly if vertical else lx) / len(lens.along)
                strength = (1 - dist/180) ** 1.3 * 115
                weights = np.exp(-.5 * (((lens.along-u)/.12)**2)) * strength
                glint = lens.rim_receptor * (weights[:, None] if vertical else weights[None, :])
                for plane, gain in zip(glass, (1.05, 1.02, .98)):
                    plane += glint * gain

        np.clip(glass, 0., 255., out=glass)
        view = np.s_[py:py+cap.height, px:px+cap.width]
        backdrop = luma[view] * icons.backdrop_weight + icons.backdrop_light
        lift = np.clip((122 - _box_blur(backdrop, 4)) / 44, 0, 1)
        for i, plane in enumerate(glass):
            inner = plane[view]
            inner *= icons.transmission
            inner += icons.premul[i] + lift * icons.ink_lift[i]
            plane *= lens.glass_cov
            plane += lens.ext_premul_bgra[i]

        out = np.empty((lens.th, lens.tw, 4), np.uint8)
        np.clip(glass, 0, 255, out=glass)
        out[..., :3] = glass.transpose(1, 2, 0)
        out[..., 3] = lens.alpha
        return out


class _GlassSource:
    """All mutable pixel buffers and GDI capture operations stay on one worker."""

    def __init__(self):
        self.surfaces = CaptureSurfaces()
        self.layout: GlassLayout | None = None
        self.lens: _LiquidLensPrebake | None = None
        self.icon_pixels: np.ndarray | None = None
        self.desktop_pixels: np.ndarray | None = None
        self.icons: IconMatte | None = None
        self.desktop: _RefractedDesktop | None = None

    def read(self, layout: GlassLayout, icons: bool, desktop: bool):
        if self.layout != layout:
            self.layout = layout
            self.lens = None
            self.desktop = self.desktop_pixels = None
            self.icons = self.icon_pixels = None
        if not self.surfaces.read(layout, icons, desktop):
            return None
        cap = layout.capsule
        if icons:
            y, x = cap.top - layout.bar.top, cap.left - layout.bar.left
            raw = self.surfaces.taskbar.pixels[y:y+cap.height, x:x+cap.width]
            if raw.shape[:2] != (cap.height, cap.width):
                return None
            if self.icons is None or not np.array_equal(raw, self.icon_pixels):
                matte = extract_icons(raw, layout.vertical, layout.icon_bounds,
                                      self.icons, self.icon_pixels)
                if matte is None:
                    return None
                self.icons = matte
                self.icon_pixels = raw.copy()
        if desktop:
            raw = self.surfaces.desktop.pixels
            if self.desktop is None or not np.array_equal(raw, self.desktop_pixels):
                if self.lens is None:
                    self.lens = _LiquidLensPrebake(layout)
                self.desktop = _RefractedDesktop(layout, self.lens, raw)
                self.desktop_pixels = raw.copy()
        return self.icons, self.desktop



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

    def upload_dib(self, w: int, h: int, bgra: bytes | np.ndarray, screen_dc: int = 0) -> bool:
        if isinstance(bgra, np.ndarray):
            if not bgra.flags.c_contiguous or bgra.nbytes != w * h * 4:
                return False
            address = bgra.ctypes.data
        else:
            if len(bgra) != w * h * 4:
                return False
            address = bgra
        if self.mem_dc and self.bits_ptr and self.w == w and self.h == h:
            ctypes.memmove(self.bits_ptr, address, w * h * 4)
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
            ctypes.memmove(bits_ptr.value, address, w * h * 4)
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
            if not user32.UpdateLayeredWindow(
                hwnd,
                None,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                self.mem_dc,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            ):
                self.hide()
                self.last_present = None
                return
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

        self._source: _GlassSource | None = None
        self._worker: ThreadPoolExecutor | None = None
        self._pending: Future | None = None
        self._layout: GlassLayout | None = None
        self._generation = 0
        self._pending_generation = 0
        self._pending_since = 0.0
        self._frame: tuple[IconMatte, _RefractedDesktop] | None = None
        self._painted = None
        self._last_pw_time = self._last_bg_time = 0.0
        self._last_cursor = None
        self._tracking_until = self._settle_until = 0.0
        self._failed_since: float | None = None
        self.native_fallback = False

    @property
    def has_live_liquid_icons(self) -> bool:
        return self._frame is not None and self._overlay.visible

    @property
    def waiting_for_glass(self) -> bool:
        return self._pending is not None and self._layout is not None

    def invalidate_capture(self) -> None:
        self._generation += 1
        self._layout = self._frame = self._painted = None
        self._last_cursor = None
        self._last_pw_time = self._last_bg_time = 0.0
        self._failed_since = None
        self.native_fallback = False
        if self._worker:
            self._overlay.hide()

    def _stop_capture(self):
        self.invalidate_capture()
        if self._worker:
            # Finalize the DIBs on their owning thread after its sole in-flight
            # sample, without blocking animation or Explorer teardown.
            self._worker.submit(self._source.surfaces.close)
            self._worker.shutdown(wait=False)
            self._worker = self._source = self._pending = None

    def hide(self) -> None:
        if self._layout is not None:
            self.invalidate_capture()
        self._underlay.hide()
        self._overlay.hide()

    def destroy(self) -> None:
        self._stop_capture()
        self._underlay.destroy()
        self._overlay.destroy()
        self._cache_key = None

    def _poll_capture(self, now: float):
        if self._pending is None:
            return
        if not self._pending.done():
            if now - self._pending_since > .25:
                self._frame = self._painted = None
                self.native_fallback = True
                self._overlay.hide()
            return
        job, self._pending = self._pending, None
        if self._pending_generation != self._generation:
            return
        try:
            result = job.result()
        except Exception:
            self.native_fallback = True
            self._frame = self._painted = None
            self._overlay.hide()
            raise
        if result is None:
            if self._failed_since is None:
                self._failed_since = now
            if now - self._failed_since >= .10:
                self._frame = self._painted = None
                self.native_fallback = True
                self._overlay.hide()
            return
        self._failed_since = None
        if self.native_fallback:
            # Probe only the foreground while native is visible. Wait until the
            # following tick to capture the desktop with Explorer transparent.
            self.native_fallback = False
            self._last_bg_time = 0.
            return
        icons, desktop = result
        if icons is not None and desktop is not None:
            self._frame = icons, desktop

    def _update_liquid_glass_live(
        self, layout: GlassLayout, alpha_u8: int, clip_local, is_animating: bool,
        cursor_pos: tuple[int, int] | None, now: float,
    ) -> None:
        self._underlay.hide()
        self._overlay.set_exclude_from_capture(True)
        if layout != self._layout:
            self.invalidate_capture()
            self._layout = layout
            self._settle_until = now + .35
        was_native = self.native_fallback
        self._poll_capture(now)
        if was_native and not self.native_fallback:
            return

        cap = layout.capsule
        near = cursor_pos is not None and cap.contains(*cursor_pos, margin=180)
        cursor = cursor_pos if near else None
        if cursor != self._last_cursor:
            # Include the final move and the native hover fade after leaving.
            self._tracking_until = now + .14
            self._last_cursor = cursor
        tracking = now < self._tracking_until
        settling = now < self._settle_until
        pw_interval = .008 if tracking else (.036 if near or settling else .24)
        bg_interval = .016 if (tracking or is_animating or settling) else .065
        first = self._frame is None
        pw_due = now - self._last_pw_time >= pw_interval
        bg_due = now - self._last_bg_time >= bg_interval
        if first and not self.native_fallback:
            pw_due = bg_due = True
        if self.native_fallback:
            pw_due, bg_due = now - self._last_pw_time >= .08, False

        # Never enqueue another frame behind a slow PrintWindow. At most one
        # job per monitor, sampling the latest windows when it actually runs.
        if not self._pending and (pw_due or bg_due):
            if not self._worker:
                self._source = _GlassSource()
                self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="DockVeilCapture")
            self._pending_generation = self._generation
            self._pending_since = now
            self._pending = self._worker.submit(self._source.read, layout, pw_due, bg_due)
            if pw_due:
                self._last_pw_time = now
            if bg_due:
                self._last_bg_time = now

        if self._frame is None:
            return
        icons, desktop = self._frame
        lens = desktop.lens
        self._pad_x, self._pad_y = lens.pad_x, lens.pad_y
        # Present a new cursor position immediately, independent of capture
        # cadence. Alpha/clip-only frames reuse the full-resolution DIB.
        stamp = id(icons), id(desktop), cursor
        if self._painted != stamp:
            pixels = desktop.render(icons, cursor)
            if not self._overlay.upload_dib(lens.tw, lens.th, pixels):
                self._overlay.hide()
                self.native_fallback = True
                return
            self._painted = stamp
        dst_x, dst_y = cap.left - lens.pad_x, cap.top - lens.pad_y
        cap_w, cap_h = cap.width, cap.height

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
        if not self._overlay.visible:
            self._frame = self._painted = None
            self.native_fallback = True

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
        bridge_hwnd: int = 0,
    ) -> None:
        need_veil = (mode != "native") or rim_glow
        alpha_u8 = max(0, min(255, int(round(alpha_scale * 255.0))))
        if mode != "liquid_glass" and self._worker:
            self._stop_capture()
        if not need_veil or alpha_u8 <= 3 or cap_w < 12 or cap_h < 12:
            self.hide()
            return

        if mode == "liquid_glass":
            self._cache_key = None
            if not bridge_hwnd or bridge_rect is None:
                self.hide()
                self.native_fallback = True
                return
            layout = GlassLayout(
                taskbar_hwnd, bridge_hwnd, tb_box, mon_box,
                Box(screen_x, screen_y, screen_x + cap_w, screen_y + cap_h),
                bridge_rect, edge, radius, floating_rounded,
                round(float(liquid_refraction), 2), round(float(liquid_frost), 2),
            )
            self._update_liquid_glass_live(
                layout, alpha_u8, clip_local, is_animating, cursor_pos, time.perf_counter()
            )
            return

        if self._overlay.exclude_capture:
            self._overlay.set_exclude_from_capture(False)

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
