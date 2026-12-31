from __future__ import annotations

import math
from pathlib import Path
from typing import NamedTuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ART_VERSION = "v2"
ART_W = 1680
ART_H = 930
MASK_W = 280
MASK_H = 155

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / f"starry_{ART_VERSION}"

# Canonical celestial star positions in normalized [0..1] coordinates matching reference layout
STARS_NORM: list[tuple[float, float, float]] = [
    (0.244, 0.295, 0.044),  # Bright upper-left hero star
    (0.292, 0.222, 0.024),  # Upper secondary star
    (0.376, 0.224, 0.026),  # Star beside crescent moon
    (0.294, 0.545, 0.046),  # Large glowing golden orb below cypress curve
    (0.184, 0.486, 0.022),  # Lower-far-left gentle star
    (0.226, 0.402, 0.018),  # Small star near cypress tip
]
HERO_MOON_NORM = (0.434, 0.286, 0.056)  # Iconic golden crescent moon in upper center-left
SWIRL_CENTER_NORM = (0.362, 0.415)      # Big central Van Gogh vortex swirl

# 6 navigation button anchors along the left detached crescent moon spine (normalized [0..1])
CRESCENT_NAV_ANCHORS: list[tuple[float, float]] = [
    (0.1551, 0.2455),
    (0.1259, 0.3481),
    (0.1134, 0.4508),
    (0.1137, 0.5524),
    (0.1262, 0.6550),
    (0.1560, 0.7577),
]

MASTER_DIR = Path(__file__).resolve().parent.parent / "assets" / "starry_master"


class ResolvedStarryAssets(NamedTuple):
    main_tex: Path
    crescent_tex: Path
    stars_tex: Path | None
    fg_tex: Path | None
    hit_mask: Path
    nav_anchors: list[tuple[float, float]]


def resolve_starry_assets() -> ResolvedStarryAssets:
    """Prefer museum-grade chroma-keyed Starry Night master layers; fallback to procedural art."""
    m_main = MASTER_DIR / "layer_main.png"
    m_cres = MASTER_DIR / "layer_crescent.png"
    m_mask = MASTER_DIR / "hit_mask.npy"
    if m_main.exists() and m_cres.exists() and m_mask.exists():
        return ResolvedStarryAssets(
            main_tex=m_main,
            crescent_tex=m_cres,
            stars_tex=None,
            fg_tex=None,
            hit_mask=m_mask,
            nav_anchors=CRESCENT_NAV_ANCHORS,
        )
    proc = ensure_starry_assets()
    return ResolvedStarryAssets(
        main_tex=proc.sky_wave,
        crescent_tex=proc.crescent,
        stars_tex=proc.stars_moon,
        fg_tex=proc.foreground,
        hit_mask=proc.hit_mask,
        nav_anchors=[
            (0.105, 0.242),
            (0.078, 0.342),
            (0.064, 0.448),
            (0.064, 0.556),
            (0.079, 0.662),
            (0.106, 0.762),
        ],
    )


class StarryAssets(NamedTuple):
    sky_wave: Path
    crescent: Path
    stars_moon: Path
    foreground: Path
    hit_mask: Path


def _clamp_u8(v: float) -> int:
    return 0 if v < 0 else (255 if v > 255 else int(v))


def _jitter_col(
    base: tuple[int, int, int], rng: np.random.Generator, spread: int = 14
) -> tuple[int, int, int]:
    d = rng.integers(-spread, spread + 1, size=3)
    return (
        _clamp_u8(base[0] + int(d[0])),
        _clamp_u8(base[1] + int(d[1])),
        _clamp_u8(base[2] + int(d[2])),
    )


def _compute_wave_field(gw: int, gh: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    Build normalized [0..1] density masks for the organic main wave & detached left crescent,
    plus the 2D Van Gogh curl/vortex brushstroke velocity field (vx, vy).
    """
    xs = np.linspace(0.0, 1.0, gw, dtype=np.float32)
    ys = np.linspace(0.0, 1.0, gh, dtype=np.float32)
    X, Y = np.meshgrid(xs, ys)

    # --- 1. Detached Left Crescent Moon Mask ---
    # Sweeping '(' crescent on x ~ 0.015..0.22, y ~ 0.09..0.93
    yc = (Y - 0.51) / 0.415
    y_valid = np.clip(1.0 - yc * yc, 0.0, 1.0)
    # Outer left boundary curves boldly left; inner right boundary curves slightly tighter
    x_outer = 0.215 - 0.194 * np.sqrt(y_valid + 1e-6)
    x_inner = 0.222 - 0.122 * np.power(y_valid + 1e-6, 0.62)
    # Slight horn thickness taper near tips
    horn_fade = np.clip((1.0 - np.abs(yc)) * 5.2, 0.0, 1.0)
    d_left = (X - x_outer) / 0.018
    d_right = (x_inner - X) / 0.018
    crescent = np.clip(np.minimum(d_left, d_right), 0.0, 1.0) * horn_fade
    crescent = np.where(np.abs(yc) <= 1.01, crescent, 0.0).astype(np.float32)

    # --- 2. Main Organic Starry Wave Silhouette ---
    # Left concave edge hugs the crescent moon cleanly with a ~0.022 transparent gap!
    x_wave_left = 0.252 - 0.126 * np.power(np.clip(1.0 - ((Y - 0.51) / 0.43) ** 2, 0.0, 1.0) + 1e-6, 0.58)
    # Top sweeping painterly wave boundary
    y_top = (
        0.135
        - 0.032 * np.sin((X - 0.18) * 6.8)
        - 0.018 * np.cos((X - 0.30) * 11.5)
        - 0.042 * np.exp(-((X - 0.90) / 0.14) ** 2)  # Sweeping upward flame plume top-right
    )
    # Bottom undulating wave boundary
    y_bot = (
        0.828
        + 0.036 * np.sin((X - 0.22) * 5.4 + 0.6)
        + 0.024 * np.cos((X - 0.50) * 9.0)
        + 0.045 * np.exp(-((X - 0.56) / 0.18) ** 2)  # Gentle bottom sweep
    )
    # Right organic jagged wave edge with sweeping painterly flame plumes
    x_right = (
        0.885
        + 0.095 * np.exp(-((Y - 0.15) / 0.075) ** 2)  # Dramatic top-right brushstroke flame
        + 0.088 * np.exp(-((Y - 0.37) / 0.085) ** 2)  # Mid-right sweeping wing
        + 0.068 * np.exp(-((Y - 0.56) / 0.080) ** 2)  # Lower-mid brush wing
        - 0.055 * np.exp(-((Y - 0.25) / 0.055) ** 2)  # Concave bay between plumes
        - 0.040 * np.exp(-((Y - 0.47) / 0.050) ** 2)
        - 0.095 * np.clip((Y - 0.68) / 0.22, 0.0, 1.0) ** 1.4  # Taper inward at bottom-right
    )

    m_left = np.clip((X - x_wave_left) / 0.024, 0.0, 1.0)
    m_right = np.clip((x_right - X) / 0.038, 0.0, 1.0)
    m_top = np.clip((Y - y_top) / 0.030, 0.0, 1.0)
    m_bot = np.clip((y_bot - Y) / 0.032, 0.0, 1.0)
    main_wave = (m_left * m_right * m_top * m_bot).astype(np.float32)

    # Extra sweeping tail feather at bottom-left-center (just like screenshot)
    tail_d = ((X - 0.53) / 0.14) ** 2 + ((Y - 0.875 + 0.04 * (X - 0.53)) / 0.048) ** 2
    tail_mask = np.clip(1.0 - tail_d, 0.0, 1.0) * 0.85
    main_wave = np.clip(np.maximum(main_wave, tail_mask), 0.0, 1.0)

    # --- 3. Van Gogh Brushstroke Flow Field (vx, vy) ---
    # Base oceanic wave currents flowing left-to-right with graceful undulations
    vx = np.ones_like(X) * 0.92
    vy = (
        0.26 * np.cos((X - 0.18) * 6.5)
        - 0.16 * np.sin((X - 0.35) * 11.0 + Y * 3.5)
        - 0.35 * np.exp(-((X - 0.88) / 0.15) ** 2) * np.exp(-((Y - 0.20) / 0.18) ** 2)
    )

    # Add signature central Van Gogh spiral vortex
    sx, sy = SWIRL_CENTER_NORM
    dx = (X - sx) * 1.8
    dy = Y - sy
    r2 = dx * dx + dy * dy + 0.0025
    w_swirl = np.exp(-r2 / 0.022) * 2.4
    vx = vx + (-dy / np.sqrt(r2)) * w_swirl
    vy = vy + (dx / np.sqrt(r2)) * w_swirl * 0.72

    # Add swirling vortices around the hero moon & stars
    vortices = [(HERO_MOON_NORM[0], HERO_MOON_NORM[1], 0.012, 1.8)] + [
        (st[0], st[1], max(0.004, st[2] * st[2] * 3.2), 1.35) for st in STARS_NORM
    ]
    for cx, cy, sigma2, strength in vortices:
        dx = (X - cx) * 1.8
        dy = Y - cy
        r2 = dx * dx + dy * dy + 0.0012
        w = np.exp(-r2 / sigma2) * strength
        vx = vx + (-dy / np.sqrt(r2)) * w
        vy = vy + (dx / np.sqrt(r2)) * w * 0.72

    # Normalize flow vectors
    mag = np.sqrt(vx * vx + vy * vy) + 1e-6
    vx = (vx / mag).astype(np.float32)
    vy = (vy / mag).astype(np.float32)

    return main_wave, crescent, vx, vy


def _draw_impasto_stroke(
    draw: ImageDraw.ImageDraw,
    pts: list[tuple[float, float]],
    width: int,
    body_rgba: tuple[int, int, int, int],
    hi_rgba: tuple[int, int, int, int] | None = None,
    sh_rgba: tuple[int, int, int, int] | None = None,
) -> None:
    if len(pts) < 2:
        return
    if sh_rgba is not None:
        sh_pts = [(x + 1.5, y + 2.0) for x, y in pts]
        draw.line(sh_pts, fill=sh_rgba, width=max(1, width + 1), joint="curve")
    draw.line(pts, fill=body_rgba, width=max(1, width), joint="curve")
    if hi_rgba is not None and width >= 3:
        hi_pts = [(x - 0.8, y - 1.1) for x, y in pts]
        draw.line(hi_pts, fill=hi_rgba, width=max(1, width // 2), joint="curve")


def _trace_streamline(
    x0: float,
    y0: float,
    vx_grid: np.ndarray,
    vy_grid: np.ndarray,
    steps: int,
    step_px: float,
    w: int,
    h: int,
    direction: float = 1.0,
) -> list[tuple[float, float]]:
    gh, gw = vx_grid.shape
    pts: list[tuple[float, float]] = [(x0, y0)]
    x, y = x0, y0
    for _ in range(steps):
        gx = int(max(0, min(gw - 1, x / w * (gw - 1))))
        gy = int(max(0, min(gh - 1, y / h * (gh - 1))))
        vx = float(vx_grid[gy, gx]) * direction
        vy = float(vy_grid[gy, gx]) * direction
        # RK2 midpoint step
        mx = x + vx * step_px * 0.5
        my = y + vy * step_px * 0.5
        mgx = int(max(0, min(gw - 1, mx / w * (gw - 1))))
        mgy = int(max(0, min(gh - 1, my / h * (gh - 1))))
        vx2 = float(vx_grid[mgy, mgx]) * direction
        vy2 = float(vy_grid[mgy, mgx]) * direction
        x += vx2 * step_px
        y += vy2 * step_px
        if x < 2 or x >= w - 2 or y < 2 or y >= h - 2:
            break
        pts.append((x, y))
    return pts


def _paint_sky_wave(
    main_mask: np.ndarray,
    vx: np.ndarray,
    vy: np.ndarray,
    rng: np.random.Generator,
) -> Image.Image:
    w, h = ART_W, ART_H
    gh, gw = main_mask.shape

    # 1. Smooth deep Prussian-blue & midnight-teal underpainting base
    xs = np.linspace(0.0, 1.0, gw, dtype=np.float32)
    ys = np.linspace(0.0, 1.0, gh, dtype=np.float32)
    X, Y = np.meshgrid(xs, ys)

    # Interior control panel calm sky mask (x in 0.36..0.89, y in 0.22..0.73)
    ctrl_x = np.clip((X - 0.34) / 0.10, 0.0, 1.0) * np.clip((0.91 - X) / 0.08, 0.0, 1.0)
    ctrl_y = np.clip((Y - 0.19) / 0.08, 0.0, 1.0) * np.clip((0.77 - Y) / 0.09, 0.0, 1.0)
    ctrl_calm = (ctrl_x * ctrl_y).astype(np.float32)

    # Edge glow band (brighter turquoise/teal around wave perimeter!)
    edge_band = np.clip((1.0 - main_mask * 0.82) * (main_mask > 0.05), 0.0, 1.0)

    r_g = 6.0 + 18.0 * edge_band + 10.0 * (1.0 - ctrl_calm) * (1.0 - X * 0.5)
    g_g = 24.0 + 82.0 * edge_band + 36.0 * (1.0 - ctrl_calm) * np.clip(1.2 - X, 0.2, 1.0)
    b_g = 46.0 + 84.0 * edge_band + 44.0 * (1.0 - ctrl_calm)
    a_g = np.clip(main_mask * 238.0, 0.0, 242.0)
    # Slightly translucent deep midnight glass in interior sky so desktop glow subtly hints through
    a_g = a_g * (1.0 - 0.08 * ctrl_calm)

    base_small = np.stack([r_g, g_g, b_g, a_g], axis=-1).clip(0, 255).astype(np.uint8)
    img = Image.fromarray(base_small, mode="RGBA").resize((w, h), Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(img, "RGBA")

    # Palette groups for Van Gogh Starry Night brushstrokes
    deep_blues = [(7, 29, 56), (10, 44, 76), (13, 62, 92), (8, 36, 66)]
    mid_teals = [(17, 108, 120), (24, 134, 138), (34, 158, 154), (16, 86, 108)]
    bright_aquas = [(56, 188, 178), (94, 218, 204), (138, 236, 220)]
    gold_filaments = [(238, 198, 92), (252, 226, 134), (218, 174, 68)]

    # 2. Under-layer rich cobalt & teal strokes across entire wave body
    for _ in range(1800):
        nx = float(rng.uniform(0.12, 0.96))
        ny = float(rng.uniform(0.06, 0.93))
        gx = int(nx * (gw - 1))
        gy = int(ny * (gh - 1))
        m = float(main_mask[gy, gx])
        if m < 0.12:
            continue
        calm = float(ctrl_calm[gy, gx])
        # Keep strokes subtler & darker inside control zone so UI text stays crystal clear
        if calm > 0.55 and rng.random() < 0.45:
            continue

        x0, y0 = nx * w, ny * h
        steps = int(rng.integers(8, 16))
        step_px = float(rng.uniform(6.0, 11.5))
        pts = _trace_streamline(x0, y0, vx, vy, steps, step_px, w, h)
        if len(pts) < 3:
            continue

        if calm > 0.45:
            col = _jitter_col(deep_blues[int(rng.integers(0, len(deep_blues)))], rng, 10)
            alpha = int(rng.integers(55, 110))
            width = int(rng.integers(5, 11))
            _draw_impasto_stroke(draw, pts, width, (*col, alpha))
        else:
            col = _jitter_col(mid_teals[int(rng.integers(0, len(mid_teals)))], rng, 16)
            hi = _jitter_col(bright_aquas[int(rng.integers(0, len(bright_aquas)))], rng, 12)
            sh = (4, 18, 36, int(110 * m))
            alpha = int(min(245, rng.integers(145, 225) * (0.4 + 0.6 * m)))
            width = int(rng.integers(5, 12))
            _draw_impasto_stroke(
                draw,
                pts,
                width,
                (*col, alpha),
                (*hi, int(alpha * 0.52)),
                sh,
            )

    # 3. Signature Van Gogh sweeping perimeter wave ribbons & feathery flame tails!
    # Seed densely along border/plumes where main_mask transitions 0.05..0.88
    ys_b, xs_b = np.where((main_mask > 0.06) & (main_mask < 0.88))
    if len(xs_b) > 0:
        pick = rng.integers(0, len(xs_b), size=1150)
        for idx in pick:
            nx = float(xs_b[idx]) / (gw - 1) + float(rng.uniform(-0.008, 0.008))
            ny = float(ys_b[idx]) / (gh - 1) + float(rng.uniform(-0.008, 0.008))
            x0, y0 = nx * w, ny * h
            is_right_plume = nx > 0.72
            steps = int(rng.integers(12, 24 if is_right_plume else 18))
            step_px = float(rng.uniform(7.5, 13.0))
            pts = _trace_streamline(x0, y0, vx, vy, steps, step_px, w, h)
            if len(pts) < 3:
                continue
            r_choice = rng.random()
            if r_choice < 0.14:
                col = _jitter_col(gold_filaments[int(rng.integers(0, len(gold_filaments)))], rng, 10)
                alpha = int(rng.integers(110, 195))
                width = int(rng.integers(2, 5))
                _draw_impasto_stroke(draw, pts, width, (*col, alpha))
            elif r_choice < 0.62:
                col = _jitter_col(bright_aquas[int(rng.integers(0, len(bright_aquas)))], rng, 14)
                sh = (6, 30, 52, 130)
                alpha = int(rng.integers(150, 230))
                width = int(rng.integers(3, 8))
                _draw_impasto_stroke(draw, pts, width, (*col, alpha), (190, 250, 242, 110), sh)
            else:
                col = _jitter_col(mid_teals[int(rng.integers(0, len(mid_teals)))], rng, 14)
                alpha = int(rng.integers(165, 240))
                width = int(rng.integers(5, 10))
                _draw_impasto_stroke(draw, pts, width, (*col, alpha), (110, 225, 212, 95))

    # 4. Luminous painterly central swirl vortex highlight (left-center signature Van Gogh curl!)
    sx, sy = SWIRL_CENTER_NORM[0] * w, SWIRL_CENTER_NORM[1] * h
    for i in range(95):
        ang0 = float(rng.uniform(0, math.tau))
        rad = float(rng.uniform(18.0, 145.0))
        arc_pts = []
        steps = int(rng.integers(7, 14))
        for s in range(steps):
            a = ang0 + s * 0.13
            r_cur = rad + s * 1.4
            px = sx + math.cos(a) * r_cur * 1.25
            py = sy + math.sin(a) * r_cur * 0.78
            arc_pts.append((px, py))
        is_gold = (i % 5 == 0)
        col = _jitter_col(gold_filaments[0] if is_gold else bright_aquas[i % len(bright_aquas)], rng, 14)
        alpha = int(rng.integers(90, 185))
        _draw_impasto_stroke(draw, arc_pts, int(rng.integers(3, 7)), (*col, alpha))

    # 5. Subtle dark serene vignette over the interior right control zone for pristine text contrast
    vign = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    vdraw = ImageDraw.Draw(vign, "RGBA")
    vdraw.rounded_rectangle(
        [int(w * 0.35), int(h * 0.21), int(w * 0.89), int(h * 0.76)],
        radius=56,
        fill=(4, 18, 36, 138),
    )
    vign = vign.filter(ImageFilter.GaussianBlur(radius=28))
    img = Image.alpha_composite(img, vign)

    # 6. Soft fine golden rim shimmer along top/bottom interior wave crest
    draw2 = ImageDraw.Draw(img, "RGBA")
    for _ in range(180):
        nx = float(rng.uniform(0.18, 0.90))
        ny = float(rng.choice([0.13, 0.81])) + float(rng.uniform(-0.045, 0.045))
        gx = int(max(0, min(gw - 1, nx * (gw - 1))))
        gy = int(max(0, min(gh - 1, ny * (gh - 1))))
        if main_mask[gy, gx] < 0.2:
            continue
        pts = _trace_streamline(nx * w, ny * h, vx, vy, int(rng.integers(6, 13)), 8.0, w, h)
        col = _jitter_col((245, 214, 118), rng, 14)
        _draw_impasto_stroke(draw2, pts, int(rng.integers(2, 4)), (*col, int(rng.integers(65, 130))))

    return img


def _paint_crescent(crescent_mask: np.ndarray, rng: np.random.Generator) -> Image.Image:
    w, h = ART_W, ART_H
    gh, gw = crescent_mask.shape

    # Smooth teal-cobalt base inside the crescent silhouette
    r_g = 12.0 + 20.0 * crescent_mask
    g_g = 62.0 + 78.0 * crescent_mask
    b_g = 86.0 + 74.0 * crescent_mask
    a_g = np.clip(crescent_mask * 245.0, 0.0, 248.0)
    base = np.stack([r_g, g_g, b_g, a_g], axis=-1).clip(0, 255).astype(np.uint8)
    img = Image.fromarray(base, mode="RGBA").resize((w, h), Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(img, "RGBA")

    # Tangent flow curving along the crescent spine!
    teals = [(14, 96, 112), (26, 146, 148), (58, 196, 186), (110, 232, 218)]
    golds = [(245, 210, 102), (255, 234, 152)]

    for i in range(620):
        t0 = float(rng.uniform(-0.96, 0.96))
        # Lateral offset across crescent width (0 = outer left rim, 1 = inner right rim)
        u = float(rng.uniform(0.05, 0.95))
        pts = []
        n_steps = int(rng.integers(8, 18))
        dt = float(rng.uniform(0.018, 0.032)) * (1.0 if rng.random() > 0.5 else -1.0)
        for s in range(n_steps):
            t = t0 + s * dt
            if abs(t) > 0.985:
                break
            yv = max(0.0, 1.0 - t * t)
            x_out = 0.215 - 0.194 * math.sqrt(yv + 1e-6)
            x_in = 0.222 - 0.122 * (yv + 1e-6) ** 0.62
            px = (x_out + (x_in - x_out) * u) * w
            py = (0.51 + t * 0.415) * h
            pts.append((px, py))

        if len(pts) < 3:
            continue
        is_rim = u < 0.22 or u > 0.80 or abs(t0) > 0.72
        if is_rim and rng.random() < 0.28:
            col = _jitter_col(golds[i % len(golds)], rng, 10)
            _draw_impasto_stroke(draw, pts, int(rng.integers(2, 5)), (*col, int(rng.integers(140, 225))))
        else:
            col = _jitter_col(teals[i % len(teals)], rng, 15)
            hi = (158, 244, 232, 110) if is_rim else (90, 215, 205, 70)
            sh = (4, 24, 44, 120)
            _draw_impasto_stroke(
                draw,
                pts,
                int(rng.integers(3, 8)),
                (*col, int(rng.integers(150, 235))),
                hi,
                sh,
            )

    # Subtle dark recessed shadow orbs behind each of the 6 crescent nav icon anchors
    orb_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(orb_layer, "RGBA")
    for ax, ay in CRESCENT_NAV_ANCHORS:
        cx, cy = int(ax * w), int(ay * h)
        r_orb = 34
        odraw.ellipse([cx - r_orb, cy - r_orb, cx + r_orb, cy + r_orb], fill=(4, 18, 34, 145))
    orb_layer = orb_layer.filter(ImageFilter.GaussianBlur(radius=6))
    img = Image.alpha_composite(img, orb_layer)
    return img


def _paint_stars_and_moon(rng: np.random.Generator) -> Image.Image:
    w, h = ART_W, ART_H
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow, "RGBA")

    # 1. Soft atmospheric warm golden radial bloom around every star & the hero moon
    mx, my, mr = HERO_MOON_NORM[0] * w, HERO_MOON_NORM[1] * h, HERO_MOON_NORM[2] * h
    for mult, col in [(2.1, (70, 195, 185, 55)), (1.55, (230, 198, 92, 95)), (1.15, (255, 224, 118, 150))]:
        r = mr * mult
        gdraw.ellipse([mx - r, my - r, mx + r, my + r], fill=col)

    for sx_n, sy_n, sr_n in STARS_NORM:
        sx, sy, sr = sx_n * w, sy_n * h, sr_n * h
        for mult, col in [(2.3, (78, 206, 195, 48)), (1.6, (238, 204, 96, 105)), (1.05, (255, 232, 138, 175))]:
            r = sr * mult
            gdraw.ellipse([sx - r, sy - r, sx + r, sy + r], fill=col)

    img = glow.filter(ImageFilter.GaussianBlur(radius=18))
    draw = ImageDraw.Draw(img, "RGBA")

    # 2. Concentric Van Gogh impasto ring strokes around each star
    for sx_n, sy_n, sr_n in STARS_NORM:
        sx, sy, sr = sx_n * w, sy_n * h, sr_n * h
        for ring_i, r_mult in enumerate((1.75, 1.38, 1.02, 0.68)):
            rad = sr * r_mult
            n_dashes = max(7, int(rad * 0.42))
            for k in range(n_dashes):
                a0 = (k / n_dashes) * math.tau + float(rng.uniform(-0.08, 0.08))
                a1 = a0 + (math.tau / n_dashes) * 0.68
                pts = [
                    (sx + math.cos(a) * rad, sy + math.sin(a) * rad)
                    for a in np.linspace(a0, a1, 5)
                ]
                if ring_i == 0:
                    col = _jitter_col((128, 232, 214), rng, 15)
                    alpha = 145
                elif ring_i == 1:
                    col = _jitter_col((236, 212, 118), rng, 12)
                    alpha = 185
                elif ring_i == 2:
                    col = _jitter_col((255, 224, 112), rng, 10)
                    alpha = 225
                else:
                    col = (255, 246, 196)
                    alpha = 245
                _draw_impasto_stroke(draw, pts, max(2, int(sr * 0.14)), (*col, alpha))

        # Bright creamy-gold painterly core
        core_r = sr * 0.48
        draw.ellipse(
            [sx - core_r, sy - core_r, sx + core_r, sy + core_r],
            fill=(255, 245, 198, 245),
        )

    # 3. Hero Golden Crescent Moon (with concentric swirling impasto aura + midnight dark interior bite!)
    for ring_i, r_mult in enumerate((1.65, 1.34, 1.08)):
        rad = mr * r_mult
        n_dashes = 18
        for k in range(n_dashes):
            a0 = (k / n_dashes) * math.tau + float(rng.uniform(-0.05, 0.05))
            a1 = a0 + (math.tau / n_dashes) * 0.70
            pts = [(mx + math.cos(a) * rad, my + math.sin(a) * rad) for a in np.linspace(a0, a1, 5)]
            col = (118, 226, 210) if ring_i == 0 else (246, 210, 96) if ring_i == 1 else (255, 230, 126)
            _draw_impasto_stroke(draw, pts, max(3, int(mr * 0.11)), (*col, 195 if ring_i else 140))

    # Draw golden moon body then carve dark indigo night bite on upper-right to form crescent!
    moon_r = mr * 0.86
    draw.ellipse([mx - moon_r, my - moon_r, mx + moon_r, my + moon_r], fill=(252, 218, 92, 250))
    inner_r = moon_r * 0.76
    bx, by = mx + moon_r * 0.28, my - moon_r * 0.16
    draw.ellipse([bx - inner_r, by - inner_r, bx + inner_r, by + inner_r], fill=(8, 28, 52, 248))
    # Bright luminous yellow crescent rim strokes
    for s_ang in np.linspace(1.25, 4.35, 14):
        pts = [
            (mx + math.cos(a) * moon_r * 0.84, my + math.sin(a) * moon_r * 0.84)
            for a in np.linspace(s_ang, s_ang + 0.18, 4)
        ]
        _draw_impasto_stroke(draw, pts, 4, (255, 244, 178, 240))

    return img


def _paint_foreground(main_mask: np.ndarray, rng: np.random.Generator) -> Image.Image:
    """Paint the iconic dark flaming Van Gogh cypress tree (left) + Saint-Remy village horizon (bottom)."""
    w, h = ART_W, ART_H
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img, "RGBA")

    # 1. Flaming Dark Cypress Tree silhouette on left (x ~ 0.17..0.28, y ~ 0.28..0.82)
    base_x = 0.228 * w
    base_y = 0.815 * h
    tip_y = 0.285 * h

    # Solid dark core silhouette polygon (flame-shaped)
    left_edge = []
    right_edge = []
    for i in range(28):
        t = i / 27.0  # 0 at base, 1 at tip
        y = base_y - t * (base_y - tip_y)
        sway = math.sin(t * 5.2) * 16.0 * (1.0 - t * 0.35) - t * 18.0
        half_w = (76.0 * (1.0 - t) ** 0.72) * (0.82 + 0.22 * math.sin(t * 13.0))
        left_edge.append((base_x + sway - half_w, y))
        right_edge.append((base_x + sway + half_w, y))
    poly = left_edge + list(reversed(right_edge))
    draw.polygon(poly, fill=(6, 15, 26, 238))

    # Secondary smaller side flame tongue rising on left side of cypress
    sub_l, sub_r = [], []
    for i in range(18):
        t = i / 17.0
        y = base_y - t * (0.34 * h)
        sway = math.sin(t * 4.5 + 1.0) * 10.0 - 46.0 - t * 12.0
        hw = 34.0 * (1.0 - t) ** 0.75
        sub_l.append((base_x + sway - hw, y))
        sub_r.append((base_x + sway + hw, y))
    draw.polygon(sub_l + list(reversed(sub_r)), fill=(8, 18, 30, 225))

    # Sinuous upward-licking cypress impasto strokes + golden starlight rim accents!
    dark_tones = [(5, 13, 22), (10, 26, 36), (16, 38, 46), (12, 22, 34)]
    for i in range(185):
        t0 = float(rng.uniform(0.02, 0.88))
        u = float(rng.uniform(-0.92, 0.92))
        pts = []
        for s in range(9):
            t = min(0.99, t0 + s * 0.028)
            y = base_y - t * (base_y - tip_y)
            sway = math.sin(t * 5.2) * 16.0 * (1.0 - t * 0.35) - t * 18.0
            hw = 74.0 * (1.0 - t) ** 0.72
            x = base_x + sway + u * hw + math.sin(s * 0.7 + i) * 3.5
            pts.append((x, y))
        if abs(u) > 0.72 and rng.random() < 0.28:
            # Delicate golden/teal moonlight rim stroke on cypress flames
            rim = (242, 206, 108, 155) if u > 0 else (64, 178, 172, 125)
            _draw_impasto_stroke(draw, pts, int(rng.integers(2, 4)), rim)
        else:
            col = _jitter_col(dark_tones[i % len(dark_tones)], rng, 8)
            _draw_impasto_stroke(draw, pts, int(rng.integers(4, 9)), (*col, 220))

    # 2. Distant Saint-Remy Village & Rolling Hills Silhouette along lower horizon
    hill_pts = [(0.24 * w, 0.80 * h)]
    for k in range(32):
        nx = 0.24 + (k / 31.0) * 0.62
        hy = 0.742 + 0.018 * math.sin(nx * 14.0) + 0.010 * math.cos(nx * 27.0)
        hill_pts.append((nx * w, hy * h))
    hill_pts.append((0.86 * w, 0.80 * h))
    draw.polygon(hill_pts, fill=(5, 16, 30, 175))

    # Tiny painterly cottages + pointed church steeple along the horizon
    steeple_x = 0.565 * w
    steeple_y = 0.755 * h
    draw.polygon(
        [(steeple_x - 6, steeple_y), (steeple_x, steeple_y - 44), (steeple_x + 6, steeple_y)],
        fill=(7, 20, 36, 215),
    )
    for cx_n in np.linspace(0.30, 0.81, 22):
        cx = float(cx_n) * w + float(rng.uniform(-10, 10))
        cy = (0.752 + float(rng.uniform(-0.008, 0.014))) * h
        cw = float(rng.uniform(14, 28))
        ch = float(rng.uniform(10, 18))
        draw.rectangle([cx - cw * 0.5, cy - ch, cx + cw * 0.5, cy], fill=(6, 18, 34, 195))
        draw.polygon(
            [(cx - cw * 0.6, cy - ch), (cx, cy - ch - 8), (cx + cw * 0.6, cy - ch)],
            fill=(10, 26, 46, 200),
        )
        # Tiny warm golden glowing cottage windows!
        if rng.random() < 0.72:
            wx = cx + float(rng.uniform(-cw * 0.25, cw * 0.25))
            wy = cy - ch * 0.45
            draw.ellipse([wx - 4.5, wy - 4.5, wx + 4.5, wy + 4.5], fill=(255, 206, 84, 70))
            draw.rectangle([wx - 1.8, wy - 2.2, wx + 1.8, wy + 2.2], fill=(255, 232, 138, 225))

    return img


def ensure_starry_assets(force: bool = False) -> StarryAssets:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    assets = StarryAssets(
        sky_wave=ASSETS_DIR / "layer_sky_wave.png",
        crescent=ASSETS_DIR / "layer_crescent.png",
        stars_moon=ASSETS_DIR / "layer_stars_moon.png",
        foreground=ASSETS_DIR / "layer_foreground.png",
        hit_mask=ASSETS_DIR / "hit_mask.npy",
    )
    if not force and all(p.exists() for p in assets):
        return assets

    rng = np.random.default_rng(20261231)
    gw, gh = 420, 232
    main_mask, crescent_mask, vx, vy = _compute_wave_field(gw, gh)

    sky_img = _paint_sky_wave(main_mask, vx, vy, rng)
    crescent_img = _paint_crescent(crescent_mask, rng)
    stars_img = _paint_stars_and_moon(rng)
    fg_img = _paint_foreground(main_mask, rng)

    sky_img.save(assets.sky_wave, optimize=True)
    crescent_img.save(assets.crescent, optimize=True)
    stars_img.save(assets.stars_moon, optimize=True)
    fg_img.save(assets.foreground, optimize=True)

    # Combined compact boolean hit-test mask for dynamic click-through outside silhouette!
    sky_a = np.array(sky_img.getchannel("A").resize((MASK_W, MASK_H), Image.Resampling.BILINEAR))
    cr_a = np.array(crescent_img.getchannel("A").resize((MASK_W, MASK_H), Image.Resampling.BILINEAR))
    hit = np.maximum(sky_a, cr_a) >= 18
    np.save(assets.hit_mask, hit)

    return assets
