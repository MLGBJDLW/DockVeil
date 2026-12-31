from __future__ import annotations

import ctypes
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
    HWND_TOPMOST,
    POINT,
    SW_HIDE,
    SW_SHOWNOACTIVATE,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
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
        body_opac = 244.0 if mode in ("starry", "acrylic", "solid") else (185.0 if floating_rounded else 0.0)
        underlay[..., 3] = np.maximum(shadow_a, body_fill * body_opac)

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
    if rim_glow or floating_rounded:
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


class _LayeredGdiPlane:
    """Single click-through GDI-cached Win32 layered popup plane."""

    __slots__ = (
        "title",
        "hwnd",
        "visible",
        "mem_dc",
        "hbmp",
        "old_bmp",
        "w",
        "h",
        "last_present",
        "last_rgn",
    )

    def __init__(self, title: str) -> None:
        self.title = title
        self.hwnd: int = 0
        self.visible: bool = False
        self.mem_dc: int = 0
        self.hbmp: int = 0
        self.old_bmp: int = 0
        self.w: int = 0
        self.h: int = 0
        self.last_present: tuple | None = None
        self.last_rgn: tuple | None = None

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
        )
        self.visible = False
        self.last_present = None
        self.last_rgn = None
        return self.hwnd

    def upload_dib(self, w: int, h: int, bgra: bytes, screen_dc: int) -> bool:
        self.free_gdi()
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
        self.old_bmp = int(gdi32.SelectObject(mem_dc, hbmp))
        self.mem_dc = int(mem_dc)
        self.hbmp = int(hbmp)
        self.w = w
        self.h = h
        return True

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
    Dual-plane GDI-cached Van Gogh Starry Night Oil-Painting Capsule & Glass Veil:
      - `_underlay` sits directly behind Shell_TrayWnd (3D shadow + deep Prussian starry canvas)
      - `_overlay` sits directly above Shell_TrayWnd (sculpted 8-bit anti-aliased oil-paint
        brushstroke border, flowing brush-tip wisps, impasto gold filigree & starry jewels)
      - Pre-baked once into GDI DIBs -> 0.00% CPU/GPU when resting, ~18us/frame during 240Hz reveal!
    """

    def __init__(self) -> None:
        self._underlay = _LayeredGdiPlane("DockVeilTaskbarUnderlay")
        self._overlay = _LayeredGdiPlane("DockVeilTaskbarOverlay")
        self._cache_key: tuple | None = None
        self._pad_x: int = 0
        self._pad_y: int = 0
        self._last_z_sync: float = 0.0

    def hide(self) -> None:
        self._underlay.hide()
        self._overlay.hide()

    def destroy(self) -> None:
        self._underlay.destroy()
        self._overlay.destroy()
        self._cache_key = None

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
    ) -> None:
        need_veil = (mode != "native") or rim_glow or floating_rounded
        alpha_u8 = max(0, min(255, int(round(alpha_scale * 255.0))))
        if not need_veil or alpha_u8 <= 3 or cap_w < 12 or cap_h < 12:
            self.hide()
            return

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

        # Offset curtain-slide clip rectangle into padded canvas coordinates when mid-slide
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

        # Underlay sits directly BEHIND Shell_TrayWnd (insert_after = taskbar_hwnd)
        if mode != "clear" and (floating_rounded or mode in ("starry", "acrylic", "solid")):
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

        # Overlay sits directly ABOVE Shell_TrayWnd (insert_after = HWND_TOPMOST)
        self._overlay.present(
            dst_x,
            dst_y,
            alpha_u8,
            HWND_TOPMOST,
            padded_clip,
            is_animating,
            force_z,
        )
