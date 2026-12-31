from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass, field

from imgui_bundle import imgui

from .engine import EDGE_LABELS_ZH, EngineSnapshot, TaskbarSnapshot, apply_easing, compute_edge_distance


def u32(r: float, g: float, b: float, a: float = 1.0) -> int:
    ri = 0 if r <= 0.0 else (255 if r >= 1.0 else int(r * 255.0 + 0.5))
    gi = 0 if g <= 0.0 else (255 if g >= 1.0 else int(g * 255.0 + 0.5))
    bi = 0 if b <= 0.0 else (255 if b >= 1.0 else int(b * 255.0 + 0.5))
    ai = 0 if a <= 0.0 else (255 if a >= 1.0 else int(a * 255.0 + 0.5))
    return (ai << 24) | (bi << 16) | (gi << 8) | ri


GOLD_BRIGHT = (1.00, 0.93, 0.64)
GOLD_WARM = (0.98, 0.78, 0.28)
GOLD_DEEP = (0.78, 0.50, 0.14)
TEAL_GLOW = (0.36, 0.90, 0.86)
TEXT_IVORY = (0.95, 0.95, 0.90)
TEXT_SOFT = (0.72, 0.83, 0.88)
MIDNIGHT = (0.04, 0.11, 0.20)

U32_SHADOW = u32(0.01, 0.04, 0.09, 0.82)
U32_STAR_GLOW = u32(*GOLD_WARM, 0.22)
U32_STAR_FILL = u32(*GOLD_BRIGHT, 0.96)
U32_STAR_DIM = u32(*TEXT_SOFT, 0.65)
U32_ROW_HOV = u32(*TEAL_GLOW, 0.09)
U32_GROOVE_BG = u32(0.04, 0.12, 0.22, 0.85)
U32_GROOVE_BD = u32(*TEAL_GLOW, 0.28)

_STAR_UNIT_PTS: tuple[tuple[float, float], ...] = tuple(
    (
        math.cos(-math.pi * 0.5 + i * (math.pi / 5.0)) * (1.0 if i % 2 == 0 else 0.44),
        math.sin(-math.pi * 0.5 + i * (math.pi / 5.0)) * (1.0 if i % 2 == 0 else 0.44),
    )
    for i in range(10)
)

_HALO_TICKS: tuple[tuple[float, float, float, float], ...] = tuple(
    (
        math.cos(k * (math.tau / 10.0)),
        math.sin(k * (math.tau / 10.0)),
        math.cos(k * (math.tau / 10.0) + 0.32),
        math.sin(k * (math.tau / 10.0) + 0.32),
    )
    for k in range(10)
)

_UNIT_CIRCLE_12: tuple[tuple[float, float], ...] = tuple(
    (math.cos(i * math.tau / 12.0), math.sin(i * math.tau / 12.0)) for i in range(12)
)


@dataclass(slots=True)
class _DustMote:
    x: float
    y: float
    vx: float
    vy: float
    size: float
    phase: float
    life: float = -1.0


@dataclass(slots=True)
class _Meteor:
    x: float
    y: float
    vx: float
    vy: float
    age: float
    max_age: float
    length: float


@dataclass(slots=True)
class _ClickNova:
    x: float
    y: float
    age: float
    max_age: float = 0.52


@dataclass
class StarryFXEngine:
    motes: list[_DustMote] = field(default_factory=list)
    meteors: list[_Meteor] = field(default_factory=list)
    novas: list[_ClickNova] = field(default_factory=list)
    cursor_trail: deque[tuple[float, float, float]] = field(
        default_factory=lambda: deque(maxlen=28)
    )
    # 240Hz Spatial Monitor Stage Meteor Tail & Micro-Sparks!
    stage_trail: deque[tuple[float, float, float]] = field(
        default_factory=lambda: deque(maxlen=46)
    )
    stage_sparks: list[_DustMote] = field(default_factory=list)
    last_stage_norm: tuple[float, float] = (-9.0, -9.0)
    stage_edge_prox_smooth: float = 0.0
    stage_glow_center_smooth: float = 0.5

    constellation_pts: list[tuple[float, float]] = field(default_factory=list)
    constellation_edges: list[tuple[int, int, float]] = field(default_factory=list)
    toggle_anim: dict[str, float] = field(default_factory=dict)
    hover_anim: dict[str, float] = field(default_factory=dict)
    nav_halo_pos: list[float] = field(default_factory=lambda: [-1.0, -1.0])
    next_meteor_at: float = 1.8
    last_trail_pos: tuple[float, float] = (-999.0, -999.0)
    taps: int = 0

    def __post_init__(self) -> None:
        rng = random.Random(20261231)
        for _ in range(44):
            self.motes.append(
                _DustMote(
                    x=rng.uniform(0.36, 0.89),
                    y=rng.uniform(0.20, 0.78),
                    vx=rng.uniform(0.003, 0.011),
                    vy=rng.uniform(-0.006, 0.004),
                    size=rng.uniform(1.1, 2.5),
                    phase=rng.uniform(0.0, math.tau),
                )
            )
        for _ in range(18):
            self.constellation_pts.append((rng.uniform(0.38, 0.87), rng.uniform(0.24, 0.74)))

        n = len(self.constellation_pts)
        for i in range(n):
            ax, ay = self.constellation_pts[i]
            for j in range(i + 1, n):
                bx, by = self.constellation_pts[j]
                d = math.hypot((ax - bx) * 1160.0, (ay - by) * 652.0)
                if d < 155.0:
                    self.constellation_edges.append((i, j, 1.0 - d / 155.0))

    def spawn_toggle_burst(self, norm_x: float, norm_y: float, count: int = 11) -> None:
        self.taps += 1
        self.novas.append(_ClickNova(x=norm_x, y=norm_y, age=0.0))
        for _ in range(count):
            ang = random.uniform(0.0, math.tau)
            spd = random.uniform(0.028, 0.092)
            self.motes.append(
                _DustMote(
                    x=norm_x,
                    y=norm_y,
                    vx=math.cos(ang) * spd,
                    vy=math.sin(ang) * spd * 1.65,
                    size=random.uniform(1.4, 2.9),
                    phase=random.uniform(0.0, math.tau),
                    life=random.uniform(0.35, 0.72),
                )
            )

    def spawn_meteor_shower(self, origin_nx: float, origin_ny: float, count: int = 3) -> None:
        """Easter egg: launch a graceful volley of golden meteors when clicking stars/moon!"""
        for i in range(count):
            self.meteors.append(
                _Meteor(
                    x=max(0.18, min(0.85, origin_nx + random.uniform(-0.04, 0.06))),
                    y=max(0.14, min(0.65, origin_ny + random.uniform(-0.05, 0.05))),
                    vx=random.uniform(0.28, 0.46),
                    vy=random.uniform(0.08, 0.24) + i * 0.03,
                    age=0.0,
                    max_age=random.uniform(0.65, 1.05),
                    length=random.uniform(56.0, 96.0),
                )
            )

    def update_and_draw_background(
        self,
        dl,
        win_w: float,
        win_h: float,
        dt: float,
        t_now: float,
        mouse_pos: tuple[float, float],
        *,
        show_stardust: bool,
        show_meteors: bool,
        show_constellations: bool,
    ) -> None:
        dt = 0.05 if dt > 0.05 else (0.0005 if dt < 0.0005 else dt)

        # 1. Interactive Constellations near cursor
        if show_constellations:
            mx, my = mouse_pos
            if 0.0 <= mx <= win_w and 0.0 <= my <= win_h:
                r_max2 = 230.0 * 230.0
                inv_r = 1.0 / 230.0
                node_alpha = [0.0] * len(self.constellation_pts)
                pts_px: list[tuple[float, float]] = []
                for idx, (nx, ny) in enumerate(self.constellation_pts):
                    px, py = nx * win_w, ny * win_h
                    pts_px.append((px, py))
                    dx, dy = px - mx, py - my
                    d2 = dx * dx + dy * dy
                    if d2 < r_max2:
                        am = 1.0 - math.sqrt(d2) * inv_r
                        node_alpha[idx] = am
                        dl.add_circle_filled(imgui.ImVec2(px, py), 1.9, u32(*GOLD_BRIGHT, 0.50 * am), 8)
                        if d2 < 95.0 * 95.0:
                            ca = (1.0 - math.sqrt(d2) / 95.0) * 0.24
                            dl.add_line(imgui.ImVec2(mx, my), imgui.ImVec2(px, py), u32(*TEAL_GLOW, ca), 1.0)

                for i, j, edge_w in self.constellation_edges:
                    ai = node_alpha[i]
                    if ai <= 0.0 or node_alpha[j] <= 0.0:
                        continue
                    ax, ay = pts_px[i]
                    bx, by = pts_px[j]
                    dl.add_line(
                        imgui.ImVec2(ax, ay),
                        imgui.ImVec2(bx, by),
                        u32(*GOLD_WARM, min(ai, node_alpha[j]) * edge_w * 0.38),
                        1.0,
                    )

        # 2. Shooting Stars streaking across sky
        if show_meteors:
            if t_now >= self.next_meteor_at and len(self.meteors) < 2:
                self.meteors.append(
                    _Meteor(
                        x=random.uniform(0.42, 0.82),
                        y=random.uniform(0.18, 0.42),
                        vx=random.uniform(0.22, 0.38) * (-1.0 if random.random() < 0.5 else 1.0),
                        vy=random.uniform(0.14, 0.28),
                        age=0.0,
                        max_age=random.uniform(0.55, 0.95),
                        length=random.uniform(44.0, 86.0),
                    )
                )
                self.next_meteor_at = t_now + random.uniform(2.5, 5.5)

        if self.meteors:
            alive_meteors: list[_Meteor] = []
            for m in self.meteors:
                m.age += dt
                if m.age >= m.max_age:
                    continue
                m.x += m.vx * dt
                m.y += m.vy * dt
                fade = math.sin((m.age / m.max_age) * math.pi)
                hx, hy = m.x * win_w, m.y * win_h
                vx_px, vy_px = m.vx * win_w, m.vy * win_h
                inv_spd = 1.0 / (math.hypot(vx_px, vy_px) + 1e-5)
                scale_l = m.length * fade * inv_spd
                tx = hx - vx_px * scale_l
                ty = hy - vy_px * scale_l
                head_pt = imgui.ImVec2(hx, hy)
                dl.add_line(imgui.ImVec2(tx, ty), head_pt, u32(*GOLD_WARM, 0.48 * fade), 2.9)
                dl.add_line(
                    imgui.ImVec2((tx + hx) * 0.5, (ty + hy) * 0.5),
                    head_pt,
                    u32(*GOLD_BRIGHT, 0.94 * fade),
                    1.6,
                )
                dl.add_circle_filled(head_pt, 2.8 * fade, u32(1.0, 0.98, 0.86, fade), 10)
                alive_meteors.append(m)
            self.meteors = alive_meteors

        # 3. Floating Stardust & Click Sparkle Motes
        if show_stardust:
            kept: list[_DustMote] = []
            t_wave = t_now * 2.1
            for p in self.motes:
                p.x += p.vx * dt
                p.y += p.vy * dt
                if p.life >= 0.0:
                    p.life -= dt
                    if p.life <= 0.0:
                        continue
                    p.vx *= 0.96
                    p.vy *= 0.96
                    a = min(1.0, p.life * 2.3)
                else:
                    if p.x > 0.90:
                        p.x = 0.36
                    if p.y < 0.19:
                        p.y = 0.77
                    elif p.y > 0.78:
                        p.y = 0.20
                    a = 0.22 + 0.48 * (0.5 + 0.5 * math.sin(t_wave + p.phase))
                pt = imgui.ImVec2(p.x * win_w, p.y * win_h)
                dl.add_circle_filled(pt, p.size * 1.9, u32(*GOLD_WARM, a * 0.26), 8)
                dl.add_circle_filled(pt, p.size, u32(*GOLD_BRIGHT, a), 8)
                kept.append(p)
            self.motes = kept

    def draw_foreground_cursor_fx(
        self,
        fg_dl,
        win_w: float,
        win_h: float,
        dt: float,
        t_now: float,
        mouse_pos: tuple[float, float],
        cursor_inside_painting: bool,
        *,
        show_trail: bool,
        show_novas: bool,
    ) -> None:
        """
        Silky 240Hz foreground cursor trail + expanding golden click nova rings!
        """
        dt = 0.05 if dt > 0.05 else (0.0005 if dt < 0.0005 else dt)
        mx, my = mouse_pos

        if show_trail:
            if cursor_inside_painting and 0.0 <= mx <= win_w and 0.0 <= my <= win_h:
                lx, ly = self.last_trail_pos
                if math.hypot(mx - lx, my - ly) >= 2.0:
                    self.cursor_trail.append((mx, my, t_now))
                    self.last_trail_pos = (mx, my)
                    if len(self.motes) < 85 and random.random() < 0.18:
                        self.motes.append(
                            _DustMote(
                                x=mx / win_w,
                                y=my / win_h,
                                vx=random.uniform(-0.018, 0.018),
                                vy=random.uniform(-0.015, 0.025),
                                size=random.uniform(1.0, 2.0),
                                phase=0.0,
                                life=random.uniform(0.22, 0.42),
                            )
                        )

            while self.cursor_trail and (t_now - self.cursor_trail[0][2]) > 0.26:
                self.cursor_trail.popleft()

            n_pts = len(self.cursor_trail)
            if n_pts >= 2:
                pts = list(self.cursor_trail)
                for i in range(n_pts - 1):
                    x0, y0, _ = pts[i]
                    x1, y1, t1 = pts[i + 1]
                    age_frac = 1.0 - min(1.0, (t_now - t1) / 0.26)
                    seg_frac = (i + 1) / n_pts
                    w_fade = age_frac * seg_frac
                    if w_fade <= 0.02:
                        continue
                    fg_dl.add_line(
                        imgui.ImVec2(x0, y0),
                        imgui.ImVec2(x1, y1),
                        u32(*TEAL_GLOW, 0.24 * w_fade),
                        4.8 * seg_frac,
                    )
                    fg_dl.add_line(
                        imgui.ImVec2(x0, y0),
                        imgui.ImVec2(x1, y1),
                        u32(*GOLD_BRIGHT, 0.68 * w_fade),
                        1.9 * seg_frac,
                    )

        if show_novas and self.novas:
            kept_novas: list[_ClickNova] = []
            for nv in self.novas:
                nv.age += dt
                if nv.age >= nv.max_age:
                    continue
                u = nv.age / nv.max_age
                eased = 1.0 - (1.0 - u) ** 3
                fade = (1.0 - u) ** 1.6
                cx, cy = nv.x * win_w, nv.y * win_h
                cpt = imgui.ImVec2(cx, cy)
                fg_dl.add_circle(cpt, 6.0 + eased * 32.0, u32(*GOLD_BRIGHT, 0.72 * fade), 24, 1.6)
                fg_dl.add_circle(cpt, 3.0 + eased * 20.0, u32(*TEAL_GLOW, 0.42 * fade), 20, 1.0)
                kept_novas.append(nv)
            self.novas = kept_novas


def draw_shadow_text(
    dl,
    pos: imgui.ImVec2,
    text: str,
    color: int,
) -> None:
    dl.add_text(imgui.ImVec2(pos.x + 1.2, pos.y + 1.3), U32_SHADOW, text)
    dl.add_text(pos, color, text)


def draw_star_glyph(
    dl, cx: float, cy: float, r: float, filled: bool, angle_rad: float = 0.0
) -> None:
    if abs(angle_rad) < 1e-4:
        pts = [imgui.ImVec2(cx + ux * r, cy + uy * r) for ux, uy in _STAR_UNIT_PTS]
    else:
        ca, sa = math.cos(angle_rad), math.sin(angle_rad)
        pts = [
            imgui.ImVec2(cx + (ux * ca - uy * sa) * r, cy + (ux * sa + uy * ca) * r)
            for ux, uy in _STAR_UNIT_PTS
        ]
    if filled:
        c_pt = imgui.ImVec2(cx, cy)
        dl.add_circle_filled(c_pt, r * 1.68, U32_STAR_GLOW, 12)
        for i in range(10):
            dl.add_triangle_filled(c_pt, pts[i], pts[(i + 1) % 10], U32_STAR_FILL)
    else:
        pts.append(pts[0])
        dl.add_polyline(pts, U32_STAR_DIM, 1.2, 0)


def draw_four_point_spark(dl, cx: float, cy: float, r: float, col: int, angle: float = 0.0) -> None:
    """Crisp 4-point celestial starflare."""
    pts: list[imgui.ImVec2] = []
    for i in range(8):
        ang = angle + i * (math.pi * 0.25)
        rad = r if (i % 2 == 0) else (r * 0.30)
        pts.append(imgui.ImVec2(cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    c_pt = imgui.ImVec2(cx, cy)
    for i in range(8):
        dl.add_triangle_filled(c_pt, pts[i], pts[(i + 1) % 8], col)


def draw_vector_icon(
    dl,
    kind: str,
    cx: float,
    cy: float,
    r: float,
    col: int,
    sub_col: int = 0,
    t_now: float = 0.0,
) -> None:
    """
    100% pure ImDrawList vector emblem renderer — ZERO external icon fonts,
    ZERO '?' missing-glyph risks, ultra-crisp at any DPI & refresh rate!
    """
    if sub_col == 0:
        sub_col = col

    if kind == "nav_overview":
        # 2x2 Bento matrix: 3 rounded tiles + top-right 4-point twinkling star!
        s = r * 0.44
        g = r * 0.14
        for dx, dy in ((-1, -1), (-1, 1), (1, 1)):
            x0 = cx + (g if dx > 0 else -g - s)
            y0 = cy + (g if dy > 0 else -g - s)
            dl.add_rect(imgui.ImVec2(x0, y0), imgui.ImVec2(x0 + s, y0 + s), col, rounding=2.0, thickness=1.45)
        draw_four_point_spark(dl, cx + g + s * 0.5, cy - g - s * 0.5, s * 0.72, sub_col, t_now * 0.6)

    elif kind == "nav_spatial":
        # Miniature widescreen monitor + glowing docked edge bar + cursor spark
        mw, mh = r * 0.92, r * 0.66
        dl.add_rect(
            imgui.ImVec2(cx - mw, cy - mh),
            imgui.ImVec2(cx + mw, cy + mh),
            col,
            rounding=2.5,
            thickness=1.45,
        )
        # Right & bottom dock highlight + meteor dot
        dl.add_line(
            imgui.ImVec2(cx + mw - 2.6, cy - mh * 0.55),
            imgui.ImVec2(cx + mw - 2.6, cy + mh * 0.55),
            sub_col,
            2.2,
        )
        dl.add_circle_filled(imgui.ImVec2(cx - mw * 0.22, cy - mh * 0.08), 1.9, sub_col, 8)
        dl.add_line(
            imgui.ImVec2(cx - mw * 0.62, cy + mh * 0.26),
            imgui.ImVec2(cx - mw * 0.22, cy - mh * 0.08),
            sub_col,
            1.35,
        )

    elif kind == "nav_motion":
        # Dual flowing harmonic wave curves + gliding golden crest orb
        for row, amp, ph in ((-0.36, 0.26, 0.0), (0.36, 0.26, 1.4)):
            pts = [
                imgui.ImVec2(
                    cx + (-0.88 + 1.76 * (k / 10.0)) * r,
                    cy + row * r + math.sin((k / 10.0) * math.tau + ph) * amp * r,
                )
                for k in range(11)
            ]
            dl.add_polyline(pts, col if row < 0 else sub_col, 1.5, 0)
        dl.add_circle_filled(imgui.ImVec2(cx + r * 0.42, cy - r * 0.48), 2.1, sub_col, 10)

    elif kind == "nav_material":
        # Rounded floating capsule pill + sparkling 4-point prism star inside
        pw, ph = r * 0.94, r * 0.56
        dl.add_rect(
            imgui.ImVec2(cx - pw, cy - ph),
            imgui.ImVec2(cx + pw, cy + ph),
            col,
            rounding=ph,
            thickness=1.45,
        )
        draw_four_point_spark(dl, cx - r * 0.22, cy, r * 0.46, sub_col)
        dl.add_circle_filled(imgui.ImVec2(cx + r * 0.44, cy - r * 0.05), 1.7, sub_col, 8)

    elif kind == "nav_native":
        # 3 horizontal tuning tracks with staggered circular knobs
        w_line = r * 0.86
        for idx, (ry, kx) in enumerate(((-0.54, -0.32), (0.0, 0.36), (0.54, -0.12))):
            yy = cy + ry * r
            dl.add_line(imgui.ImVec2(cx - w_line, yy), imgui.ImVec2(cx + w_line, yy), col, 1.35)
            dl.add_circle_filled(imgui.ImVec2(cx + kx * r, yy), 2.3, sub_col if idx == 1 else col, 10)

    elif kind == "nav_art":
        # Sculpted double-arc Van Gogh Crescent Moon cradling a bold 4-point starflare!
        outer_pts = [
            imgui.ImVec2(
                cx - r * 0.12 + math.cos(a) * r * 0.84,
                cy + math.sin(a) * r * 0.84,
            )
            for a in [0.82 + k * (4.64 / 12.0) for k in range(13)]
        ]
        inner_pts = [
            imgui.ImVec2(
                cx + r * 0.18 + math.cos(a) * r * 0.66,
                cy - r * 0.04 + math.sin(a) * r * 0.66,
            )
            for a in [5.15 - k * (4.00 / 10.0) for k in range(11)]
        ]
        cres_poly = outer_pts + inner_pts + [outer_pts[0]]
        dl.add_polyline(cres_poly, col, 1.35, 0)
        draw_four_point_spark(dl, cx + r * 0.42, cy - r * 0.14, r * 0.54, sub_col, t_now * 0.5)

    elif kind == "eye":
        top_pts = [
            imgui.ImVec2(cx + (-1.0 + 2.0 * k / 10.0) * r, cy - math.sin(k / 10.0 * math.pi) * r * 0.62)
            for k in range(11)
        ]
        bot_pts = [
            imgui.ImVec2(cx + (-1.0 + 2.0 * k / 10.0) * r, cy + math.sin(k / 10.0 * math.pi) * r * 0.62)
            for k in range(11)
        ]
        dl.add_polyline(top_pts, col, 1.4, 0)
        dl.add_polyline(bot_pts, col, 1.4, 0)
        dl.add_circle_filled(imgui.ImVec2(cx, cy), r * 0.30, sub_col, 10)

    elif kind == "pin":
        # Crisp vertical thumbtack
        dl.add_line(imgui.ImVec2(cx - r * 0.48, cy - r * 0.72), imgui.ImVec2(cx + r * 0.48, cy - r * 0.72), col, 1.6)
        dl.add_line(imgui.ImVec2(cx - r * 0.32, cy - r * 0.72), imgui.ImVec2(cx - r * 0.56, cy + r * 0.08), col, 1.4)
        dl.add_line(imgui.ImVec2(cx + r * 0.32, cy - r * 0.72), imgui.ImVec2(cx + r * 0.56, cy + r * 0.08), col, 1.4)
        dl.add_line(imgui.ImVec2(cx - r * 0.64, cy + r * 0.08), imgui.ImVec2(cx + r * 0.64, cy + r * 0.08), col, 1.6)
        dl.add_line(imgui.ImVec2(cx, cy + r * 0.08), imgui.ImVec2(cx, cy + r * 0.85), sub_col, 1.6)

    elif kind == "rotate":
        pts = [
            imgui.ImVec2(cx + math.cos(a) * r * 0.76, cy + math.sin(a) * r * 0.76)
            for a in [-0.4 + k * (4.7 / 12.0) for k in range(13)]
        ]
        dl.add_polyline(pts, col, 1.5, 0)
        hx, hy = cx + math.cos(-0.4) * r * 0.76, cy + math.sin(-0.4) * r * 0.76
        dl.add_triangle_filled(
            imgui.ImVec2(hx + 2.8, hy + 1.8),
            imgui.ImVec2(hx - 3.0, hy + 1.6),
            imgui.ImVec2(hx + 0.6, hy - 3.4),
            sub_col,
        )

    elif kind in ("tray", "chevron_down"):
        # Tray dock tray + downward chevron
        dl.add_polyline(
            [
                imgui.ImVec2(cx - r * 0.55, cy - r * 0.32),
                imgui.ImVec2(cx, cy + r * 0.22),
                imgui.ImVec2(cx + r * 0.55, cy - r * 0.32),
            ],
            col,
            1.6,
            0,
        )
        dl.add_polyline(
            [
                imgui.ImVec2(cx - r * 0.74, cy + r * 0.25),
                imgui.ImVec2(cx - r * 0.74, cy + r * 0.68),
                imgui.ImVec2(cx + r * 0.74, cy + r * 0.68),
                imgui.ImVec2(cx + r * 0.74, cy + r * 0.25),
            ],
            sub_col,
            1.35,
            0,
        )

    elif kind == "shield":
        pts = [
            imgui.ImVec2(cx, cy - r * 0.86),
            imgui.ImVec2(cx + r * 0.72, cy - r * 0.52),
            imgui.ImVec2(cx + r * 0.62, cy + r * 0.18),
            imgui.ImVec2(cx, cy + r * 0.86),
            imgui.ImVec2(cx - r * 0.62, cy + r * 0.18),
            imgui.ImVec2(cx - r * 0.72, cy - r * 0.52),
            imgui.ImVec2(cx, cy - r * 0.86),
        ]
        dl.add_polyline(pts, col, 1.45, 0)
        dl.add_polyline(
            [
                imgui.ImVec2(cx - r * 0.28, cy + r * 0.02),
                imgui.ImVec2(cx - r * 0.04, cy + r * 0.26),
                imgui.ImVec2(cx + r * 0.34, cy - r * 0.18),
            ],
            sub_col,
            1.5,
            0,
        )

    elif kind == "power":
        pts = [
            imgui.ImVec2(cx + math.cos(a) * r * 0.74, cy + r * 0.06 + math.sin(a) * r * 0.74)
            for a in [-0.92 + k * ((math.tau - 1.30) / 12.0) for k in range(13)]
        ]
        dl.add_polyline(pts, col, 1.55, 0)
        dl.add_line(imgui.ImVec2(cx, cy - r * 0.84), imgui.ImVec2(cx, cy + r * 0.08), col, 1.65)

    elif kind == "expand":
        s = r * 0.72
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            dl.add_polyline(
                [
                    imgui.ImVec2(cx + sx * s * 0.35, cy + sy * s),
                    imgui.ImVec2(cx + sx * s, cy + sy * s),
                    imgui.ImVec2(cx + sx * s, cy + sy * s * 0.35),
                ],
                col,
                1.45,
                0,
            )

    elif kind == "gear":
        dl.add_circle(imgui.ImVec2(cx, cy), r * 0.56, col, 12, 1.45)
        dl.add_circle_filled(imgui.ImVec2(cx, cy), r * 0.22, sub_col, 8)
        for ux, uy in _UNIT_CIRCLE_12[::2]:
            dl.add_line(
                imgui.ImVec2(cx + ux * r * 0.56, cy + uy * r * 0.56),
                imgui.ImVec2(cx + ux * r * 0.86, cy + uy * r * 0.86),
                col,
                1.55,
            )


def starry_toggle(
    uid: str,
    label: str,
    value: bool,
    fx: StarryFXEngine,
    win_w: float,
    win_h: float,
    width: float,
    tooltip: str = "",
) -> tuple[bool, bool]:
    row_h = 34.0
    pos = imgui.get_cursor_screen_pos()
    dl = imgui.get_window_draw_list()

    clicked = imgui.invisible_button(f"##stog_{uid}", imgui.ImVec2(width, row_h))
    hov = imgui.is_item_hovered()
    if hov:
        imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

    dt = min(0.05, max(0.0005, imgui.get_io().delta_time))
    k_lerp = 1.0 - math.exp(-18.0 * dt)

    prev = fx.toggle_anim.get(uid, 1.0 if value else 0.0)
    target = 1.0 if value else 0.0
    t = prev + (target - prev) * k_lerp if abs(target - prev) > 0.0005 else target
    fx.toggle_anim[uid] = t

    h_prev = fx.hover_anim.get(uid, 0.0)
    h_tgt = 1.0 if hov else 0.0
    h_t = h_prev + (h_tgt - h_prev) * k_lerp if abs(h_tgt - h_prev) > 0.001 else h_tgt
    fx.hover_anim[uid] = h_t

    cy = pos.y + row_h * 0.5

    if h_t > 0.01:
        dl.add_rect_filled(
            imgui.ImVec2(pos.x - 5.0, pos.y + 1.0),
            imgui.ImVec2(pos.x + width + 5.0, pos.y + row_h - 1.0),
            u32(*TEAL_GLOW, 0.10 * h_t),
            12.0,
        )
        dl.add_rect(
            imgui.ImVec2(pos.x - 5.0, pos.y + 1.0),
            imgui.ImVec2(pos.x + width + 5.0, pos.y + row_h - 1.0),
            u32(*GOLD_BRIGHT, 0.24 * h_t),
            rounding=12.0,
            thickness=1.0,
        )

    draw_star_glyph(
        dl,
        pos.x + 9.0,
        cy,
        5.6 * (1.0 + 0.22 * h_t),
        filled=value,
        angle_rad=h_t * 0.32,
    )

    txt_sz = imgui.calc_text_size(label)
    lbl_col = u32(*TEXT_IVORY, 0.78 + 0.22 * max(t, h_t))
    draw_shadow_text(dl, imgui.ImVec2(pos.x + 23.5 + h_t * 1.6, cy - txt_sz.y * 0.5), label, lbl_col)

    tw, th = 46.0, 21.5
    tx0 = pos.x + width - tw
    ty0 = cy - th * 0.5
    tx1 = tx0 + tw
    ty1 = ty0 + th
    rad = th * 0.5

    bloom_a = 0.08 + 0.28 * t + 0.12 * h_t
    dl.add_rect_filled(
        imgui.ImVec2(tx0 - 3.5, ty0 - 3.5),
        imgui.ImVec2(tx1 + 3.5, ty1 + 3.5),
        u32(*GOLD_WARM, bloom_a),
        rad + 3.5,
    )

    p_min = imgui.ImVec2(tx0, ty0)
    p_max = imgui.ImVec2(tx1, ty1)
    dl.add_rect_filled(
        p_min,
        p_max,
        u32(0.09 + 0.54 * t, 0.13 + 0.36 * t, 0.19 - 0.06 * t, 0.90),
        rad,
    )

    if t > 0.05:
        dl.add_rect_filled(
            imgui.ImVec2(tx0 + 1.5, ty0 + 1.5),
            imgui.ImVec2(tx1 - 1.5, ty1 - 1.5),
            u32(*GOLD_WARM, 0.32 * t),
            rad - 1.5,
        )

    dl.add_rect(
        p_min,
        p_max,
        u32(*GOLD_BRIGHT, 0.36 + 0.52 * t + 0.12 * h_t),
        rounding=rad,
        thickness=1.25,
    )

    knob_r = th * (0.39 + 0.03 * h_t)
    kx = tx0 + rad + t * (tw - th)
    k_pt = imgui.ImVec2(kx, cy)
    dl.add_circle_filled(k_pt, knob_r * (1.48 + 0.15 * h_t), u32(*GOLD_WARM, 0.25 + 0.32 * t), 16)
    dl.add_circle_filled(
        k_pt,
        knob_r,
        u32(0.78 + 0.22 * t, 0.66 + 0.24 * t, 0.38 + 0.24 * t, 0.95),
        16,
    )
    dl.add_circle_filled(
        imgui.ImVec2(kx - knob_r * 0.16, cy - knob_r * 0.18),
        knob_r * 0.56,
        u32(1.0, 0.97, 0.80, 0.55 + 0.42 * t),
        12,
    )

    if hov and tooltip:
        imgui.set_tooltip(tooltip)

    if clicked:
        new_val = not value
        fx.spawn_toggle_burst(kx / max(1.0, win_w), cy / max(1.0, win_h))
        return True, new_val
    return False, value


def starry_slider_float(
    uid: str,
    label: str,
    value: float,
    vmin: float,
    vmax: float,
    fmt: str,
    width: float,
    fx: StarryFXEngine | None = None,
    win_w: float = 1160.0,
    win_h: float = 652.0,
) -> tuple[bool, float]:
    pos = imgui.get_cursor_screen_pos()
    dl = imgui.get_window_draw_list()
    total_h = 34.0

    val_str = fmt % value
    vsz = imgui.calc_text_size(val_str)
    draw_shadow_text(dl, imgui.ImVec2(pos.x + 2.0, pos.y), label, u32(*TEXT_IVORY, 0.92))
    draw_shadow_text(dl, imgui.ImVec2(pos.x + width - vsz.x - 2.0, pos.y), val_str, u32(*GOLD_BRIGHT, 0.98))

    track_y = pos.y + 23.5
    imgui.set_cursor_screen_pos(imgui.ImVec2(pos.x, pos.y + 13.5))
    imgui.invisible_button(f"##ssl_{uid}", imgui.ImVec2(width, 20.0))
    active = imgui.is_item_active()
    hov = imgui.is_item_hovered()
    if hov or active:
        imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

    changed = False
    new_val = value
    io = imgui.get_io()
    if active:
        mx = io.mouse_pos.x
        frac = max(0.0, min(1.0, (mx - pos.x) / max(1.0, width)))
        new_val = vmin + frac * (vmax - vmin)
        if abs(new_val - value) > 1e-6:
            changed = True
    elif hov and abs(io.mouse_wheel) > 0.01:
        step = max((vmax - vmin) / 40.0, 1.0 if (vmax - vmin) >= 10.0 else 0.02)
        new_val = max(vmin, min(vmax, value + io.mouse_wheel * step))
        if abs(new_val - value) > 1e-6:
            changed = True

    frac = max(0.0, min(1.0, (new_val - vmin) / max(1e-6, vmax - vmin)))
    fill_x = pos.x + frac * width

    if changed and fx is not None and len(fx.motes) < 90 and random.random() < 0.35:
        fx.motes.append(
            _DustMote(
                x=fill_x / max(1.0, win_w),
                y=track_y / max(1.0, win_h),
                vx=random.uniform(-0.025, 0.025),
                vy=random.uniform(-0.035, 0.015),
                size=random.uniform(1.1, 2.2),
                phase=0.0,
                life=0.30,
            )
        )

    t_min = imgui.ImVec2(pos.x, track_y - 3.0)
    t_max = imgui.ImVec2(pos.x + width, track_y + 3.0)
    dl.add_rect_filled(t_min, t_max, U32_GROOVE_BG, 3.0)
    dl.add_rect(t_min, t_max, u32(*GOLD_BRIGHT, 0.45) if hov else U32_GROOVE_BD, rounding=3.0, thickness=1.0)

    if frac > 0.005:
        dl.add_rect_filled(
            imgui.ImVec2(pos.x, track_y - 4.5),
            imgui.ImVec2(fill_x, track_y + 4.5),
            u32(*GOLD_WARM, 0.24),
            4.5,
        )
        dl.add_rect_filled(
            imgui.ImVec2(pos.x, track_y - 2.6),
            imgui.ImVec2(fill_x, track_y + 2.6),
            u32(*GOLD_WARM, 0.94),
            2.6,
        )

    kr = 7.5 if active else (6.7 if hov else 5.7)
    k_pt = imgui.ImVec2(fill_x, track_y)
    dl.add_circle_filled(k_pt, kr * 1.85, u32(*GOLD_WARM, 0.36 if (active or hov) else 0.18), 16)
    dl.add_circle_filled(k_pt, kr, u32(*GOLD_WARM, 0.98), 16)
    dl.add_circle_filled(imgui.ImVec2(fill_x - 1.2, track_y - 1.2), kr * 0.50, u32(1.0, 0.98, 0.84, 0.95), 12)

    imgui.set_cursor_screen_pos(imgui.ImVec2(pos.x, pos.y + total_h + 2.0))
    imgui.dummy(imgui.ImVec2(0.0, 0.0))
    return changed, new_val


def starry_slider_int(
    uid: str,
    label: str,
    value: int,
    vmin: int,
    vmax: int,
    fmt: str,
    width: float,
    fx: StarryFXEngine | None = None,
) -> tuple[bool, int]:
    ch, fv = starry_slider_float(
        uid, label, float(value), float(vmin), float(vmax), fmt.replace("%d", "%.0f"), width, fx=fx
    )
    iv = int(round(fv))
    return (iv != value), iv


def starry_pills(
    uid: str,
    options: list[tuple[str, str]],
    current: str,
    width: float,
    height: float = 28.0,
    tooltips: dict[str, str] | None = None,
) -> tuple[bool, str]:
    pos = imgui.get_cursor_screen_pos()
    dl = imgui.get_window_draw_list()
    n = max(1, len(options))
    gap = 6.0
    pill_w = (width - gap * (n - 1)) / n

    changed = False
    out = current
    for i, (key, label) in enumerate(options):
        x0 = pos.x + i * (pill_w + gap)
        y0 = pos.y
        x1 = x0 + pill_w
        y1 = y0 + height
        active = key == current

        imgui.set_cursor_screen_pos(imgui.ImVec2(x0, y0))
        hit = imgui.invisible_button(f"##sp_{uid}_{key}", imgui.ImVec2(pill_w, height))
        hov = imgui.is_item_hovered()
        if hov:
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
            if tooltips and key in tooltips:
                imgui.set_tooltip(tooltips[key])

        p0 = imgui.ImVec2(x0, y0 - (1.0 if hov and not active else 0.0))
        p1 = imgui.ImVec2(x1, y1 - (1.0 if hov and not active else 0.0))
        if active:
            dl.add_rect_filled(imgui.ImVec2(x0 - 2.0, y0 - 2.0), imgui.ImVec2(x1 + 2.0, y1 + 2.0), u32(*GOLD_WARM, 0.20), 14.0)
            dl.add_rect_filled(p0, p1, u32(0.18, 0.24, 0.30, 0.78), 12.0)
            dl.add_rect(p0, p1, u32(*GOLD_BRIGHT, 0.92), rounding=12.0, thickness=1.3)
        else:
            dl.add_rect_filled(p0, p1, u32(0.05, 0.14, 0.24, 0.72 if hov else 0.48), 12.0)
            dl.add_rect(p0, p1, u32(*GOLD_BRIGHT if hov else TEAL_GLOW, 0.55 if hov else 0.22), rounding=12.0, thickness=1.0)

        tsz = imgui.calc_text_size(label)
        tcol = u32(*GOLD_BRIGHT, 0.98) if active else u32(*TEXT_IVORY if hov else TEXT_SOFT, 0.94)
        draw_shadow_text(dl, imgui.ImVec2(x0 + (pill_w - tsz.x) * 0.5, p0.y + (height - tsz.y) * 0.5), label, tcol)

        if hit and not active:
            changed = True
            out = key

    imgui.set_cursor_screen_pos(imgui.ImVec2(pos.x, pos.y + height + 6.0))
    imgui.dummy(imgui.ImVec2(0.0, 0.0))
    return changed, out


def starry_button(
    uid: str,
    label: str,
    width: float,
    height: float = 30.0,
    danger: bool = False,
    gold: bool = False,
    icon_kind: str = "",
) -> bool:
    pos = imgui.get_cursor_screen_pos()
    dl = imgui.get_window_draw_list()
    hit = imgui.invisible_button(f"##sbtn_{uid}", imgui.ImVec2(width, height))
    hov = imgui.is_item_hovered()
    act = imgui.is_item_active()
    if hov:
        imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

    lift = 1.0 if act else (-1.0 if hov else 0.0)
    p0 = imgui.ImVec2(pos.x, pos.y + lift)
    p1 = imgui.ImVec2(pos.x + width, pos.y + height + lift)

    if danger:
        bg = u32(0.45, 0.11, 0.17, 0.72 if hov else 0.44)
        bd = u32(0.98, 0.46, 0.52, 0.90 if hov else 0.52)
        tc = u32(1.0, 0.86, 0.88, 0.98)
    elif gold:
        if hov:
            dl.add_rect_filled(imgui.ImVec2(p0.x - 2.5, p0.y - 2.5), imgui.ImVec2(p1.x + 2.5, p1.y + 2.5), u32(*GOLD_WARM, 0.18), 13.0)
        bg = u32(0.35, 0.26, 0.11, 0.74 if hov else 0.50)
        bd = u32(*GOLD_BRIGHT, 0.95 if hov else 0.62)
        tc = u32(*GOLD_BRIGHT, 0.99)
    else:
        bg = u32(0.08, 0.21, 0.33, 0.76 if hov else 0.52)
        bd = u32(*GOLD_BRIGHT if hov else TEAL_GLOW, 0.72 if hov else 0.32)
        tc = u32(*TEXT_IVORY, 0.97)

    dl.add_rect_filled(p0, p1, bg, 11.0)
    dl.add_rect(p0, p1, bd, rounding=11.0, thickness=1.15)
    tsz = imgui.calc_text_size(label)

    if icon_kind == "star":
        total_w = 16.0 + tsz.x
        sx = p0.x + (width - total_w) * 0.5
        cy = p0.y + height * 0.5
        draw_star_glyph(dl, sx + 5.5, cy, 5.2, filled=True)
        draw_shadow_text(dl, imgui.ImVec2(sx + 16.0, cy - tsz.y * 0.5), label, tc)
    elif icon_kind:
        total_w = 17.0 + tsz.x
        sx = p0.x + (width - total_w) * 0.5
        cy = p0.y + height * 0.5
        draw_vector_icon(dl, icon_kind, sx + 6.0, cy, 6.2, tc, u32(*GOLD_BRIGHT, 0.98))
        draw_shadow_text(dl, imgui.ImVec2(sx + 17.0, cy - tsz.y * 0.5), label, tc)
    else:
        draw_shadow_text(dl, imgui.ImVec2(p0.x + (width - tsz.x) * 0.5, p0.y + (height - tsz.y) * 0.5), label, tc)
    return hit


def draw_crescent_nav(
    dl,
    win_w: float,
    win_h: float,
    anchors: list[tuple[float, float]],
    items: list[tuple[str, str, str]],
    active_idx: int,
    t_now: float,
    fx: StarryFXEngine,
) -> int:
    """
    6 circular Starry Icon Medallions along the left detached Crescent Moon arc:
      - Pure circular icon medallions matching the Van Gogh reference artwork (no right-side text labels!)
      - 100% pure ImDrawList vector emblems (ZERO FontAwesome / ZERO '?' risk!)
      - Rich multi-line Chinese long-form description card on hover
      - Smooth spring-gliding Van Gogh Golden Sun Halo on the active stop
      - Magnetic cursor pull, spring hover bloom & mouse-wheel page cycling!
    """
    new_idx = active_idx
    r_orb = 19.5
    pulse = 0.5 + 0.5 * math.sin(t_now * 2.8)
    cos_r = math.cos(t_now * 0.52)
    sin_r = math.sin(t_now * 0.52)

    io = imgui.get_io()
    dt = min(0.05, max(0.0005, io.delta_time))
    k_lerp = 1.0 - math.exp(-16.0 * dt)
    mp = io.mouse_pos

    # Mouse-wheel scrolling anywhere over the left crescent moon cycles tabs!
    if 0.0 <= mp.x <= win_w * 0.22 and 0.08 * win_h <= mp.y <= 0.92 * win_h and abs(io.mouse_wheel) > 0.05:
        step = -1 if io.mouse_wheel > 0 else 1
        new_idx = max(0, min(len(items) - 1, active_idx + step))

    # Smoothly glide the golden Van Gogh Sun Halo along the crescent spine toward active tab!
    act_ax, act_ay = anchors[min(active_idx, len(anchors) - 1)]
    tgt_hx, tgt_hy = act_ax * win_w, act_ay * win_h
    if fx.nav_halo_pos[0] < 0.0:
        fx.nav_halo_pos = [tgt_hx, tgt_hy]
    else:
        fx.nav_halo_pos[0] += (tgt_hx - fx.nav_halo_pos[0]) * (1.0 - math.exp(-15.0 * dt))
        fx.nav_halo_pos[1] += (tgt_hy - fx.nav_halo_pos[1]) * (1.0 - math.exp(-15.0 * dt))

    hx, hy = fx.nav_halo_pos
    h_pt = imgui.ImVec2(hx, hy)
    dl.add_circle_filled(h_pt, r_orb + 14.5 + 2.2 * pulse, u32(*GOLD_WARM, 0.17), 26)
    dl.add_circle_filled(h_pt, r_orb + 8.2 + 1.1 * pulse, u32(*GOLD_WARM, 0.36), 26)
    dl.add_circle_filled(h_pt, r_orb + 2.4, u32(*GOLD_BRIGHT, 0.90), 24)
    rr = r_orb + 6.4
    tick_col = u32(*GOLD_BRIGHT, 0.84)
    for ca0, sa0, ca1, sa1 in _HALO_TICKS:
        rx0 = (ca0 * cos_r - sa0 * sin_r) * rr
        ry0 = (sa0 * cos_r + ca0 * sin_r) * rr
        rx1 = (ca1 * cos_r - sa1 * sin_r) * rr
        ry1 = (sa1 * cos_r + ca1 * sin_r) * rr
        dl.add_line(imgui.ImVec2(hx + rx0, hy + ry0), imgui.ImVec2(hx + rx1, hy + ry1), tick_col, 2.1)

    for i, ((ax, ay), (icon_kind, title_zh, long_desc)) in enumerate(zip(anchors, items)):
        base_cx = ax * win_w
        base_cy = ay * win_h
        active = i == active_idx

        hit_r = r_orb + 6.0
        imgui.set_cursor_screen_pos(imgui.ImVec2(base_cx - hit_r, base_cy - hit_r))
        clicked = imgui.invisible_button(f"##cnav_{i}", imgui.ImVec2(hit_r * 2.0, hit_r * 2.0))
        hov = imgui.is_item_hovered()
        if hov:
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

        nkey = f"nav_{i}"
        hp = fx.hover_anim.get(nkey, 0.0)
        ht = 1.0 if hov else 0.0
        h_val = hp + (ht - hp) * k_lerp if abs(ht - hp) > 0.001 else ht
        fx.hover_anim[nkey] = h_val

        # Subtle magnetic pull toward cursor on hover
        mag_x = max(-3.2, min(3.2, (mp.x - base_cx) * 0.12)) * h_val
        mag_y = max(-3.0, min(3.0, (mp.y - base_cy) * 0.12)) * h_val
        cx = base_cx + mag_x
        cy = base_cy + mag_y
        c_pt = imgui.ImVec2(cx, cy)
        cur_r = r_orb + 2.2 * h_val

        if active:
            dl.add_circle_filled(c_pt, r_orb - 1.8 + 1.0 * h_val, u32(0.07, 0.13, 0.20, 0.93), 24)
            dl.add_circle(c_pt, r_orb - 1.8 + 1.0 * h_val, u32(*GOLD_BRIGHT, 0.55), 24, 1.1)
        else:
            if h_val > 0.02:
                dl.add_circle_filled(c_pt, cur_r + 5.0, u32(*GOLD_WARM, 0.20 * h_val), 24)
                dl.add_circle_filled(c_pt, cur_r + 2.2, u32(*TEAL_GLOW, 0.16 * h_val), 24)
            dl.add_circle_filled(c_pt, cur_r, u32(0.03, 0.10, 0.19, 0.72 + 0.18 * h_val), 24)
            dl.add_circle(
                c_pt,
                cur_r,
                u32(*GOLD_BRIGHT if h_val > 0.32 else TEAL_GLOW, 0.36 + 0.56 * h_val),
                24,
                1.1 + 0.55 * h_val,
            )

        # Crisp vector emblem centered inside the circular medallion
        ic_main = u32(*GOLD_BRIGHT, 1.0) if active else u32(*TEXT_IVORY if hov else TEXT_SOFT, 0.95)
        ic_sub = u32(*GOLD_BRIGHT, 1.0) if (active or hov) else u32(*TEAL_GLOW, 0.90)
        draw_vector_icon(dl, icon_kind, cx, cy, 9.4 + 0.8 * h_val, ic_main, ic_sub, t_now)

        # Rich Starry Night long-form hover tooltip card (pure vector star emblem, zero Dingbat '?' risk!)
        if hov:
            imgui.push_style_var(imgui.StyleVar_.window_padding, imgui.ImVec2(14.0, 10.0))
            imgui.push_style_var(imgui.StyleVar_.popup_border_size, 1.2)
            imgui.begin_tooltip()
            t_dl = imgui.get_window_draw_list()
            tp = imgui.get_cursor_screen_pos()
            draw_star_glyph(t_dl, tp.x + 6.5, tp.y + 9.0, 5.6, filled=True, angle_rad=t_now * 0.7)
            imgui.set_cursor_screen_pos(imgui.ImVec2(tp.x + 18.0, tp.y))
            imgui.text_colored(imgui.ImVec4(*GOLD_BRIGHT, 1.0), title_zh)
            imgui.spacing()
            imgui.push_text_wrap_pos(325.0)
            imgui.text_colored(imgui.ImVec4(*TEXT_IVORY, 0.94), long_desc)
            imgui.text_colored(imgui.ImVec4(*TEAL_GLOW, 0.82), "（弯月导航区支持鼠标滚轮上下翻页）")
            imgui.pop_text_wrap_pos()
            imgui.end_tooltip()
            imgui.pop_style_var(2)

        if clicked:
            new_idx = i
            fx.spawn_toggle_burst(cx / max(1.0, win_w), cy / max(1.0, win_h), count=9)

    return new_idx


def draw_starry_spatial_stage(
    snap: EngineSnapshot,
    live_cursor_pos: tuple[int, int],
    dt: float,
    fx: StarryFXEngine,
    trigger_zone_px: int,
    expand_work_area: bool,
    floating_rounded: bool,
    edge_glow_enabled: bool,
    glow_follow_cursor: bool,
    width: float,
    t_now: float,
    on_screen_click=None,
    reveal_mode: str = "overlay",
    taskbar_thickness_pct: float = 1.0,
    taskbar_length_pct: float = 1.0,
    length_inset_px: int = 24,
) -> str | None:
    """
    240Hz Zero-Lag Celestial Spatial Monitor Stage featuring:
      - Direct 240Hz live desktop cursor mapping (0ms latency!)
      - Blazing 3-layer Golden-Turquoise Meteor/Shooting-Star Comet Tail + shedding stardust sparks
      - Rotating 4-point Starflare cursor head + proximity magnetic tether to docked edge
      - Live Progressive Edge Glow preview (dim/short/thin when far -> bright/long/thick when near!)
    """
    pos = imgui.get_cursor_screen_pos()
    dl = imgui.get_window_draw_list()
    stage_h = 166.0
    dt_clamped = min(0.05, max(0.0005, dt))

    tb: TaskbarSnapshot | None = snap.taskbars[0] if snap.taskbars else None
    mon_left = tb.mon_full.left if tb else 0
    mon_top = tb.mon_full.top if tb else 0
    mon_w = tb.mon_full.width if tb else 2560
    mon_h = tb.mon_full.height if tb else 1600
    aspect = max(1.25, min(2.2, mon_w / max(1, mon_h)))

    mh = stage_h - 56.0
    mw = min(width - 136.0, mh * aspect)
    mh = mw / aspect
    mx0 = pos.x + (width - mw) * 0.5
    my0 = pos.y + (stage_h - mh) * 0.5
    mx1 = mx0 + mw
    my1 = my0 + mh

    imgui.set_cursor_screen_pos(imgui.ImVec2(mx0, my0))
    mon_clicked = imgui.invisible_button("##stage_mon_screen", imgui.ImVec2(mw, mh))
    mon_hov = imgui.is_item_hovered()
    if mon_hov:
        imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
        imgui.set_tooltip("点击迷你屏幕立即预览唤出任务栏（240Hz 实时流星光标映射中）")
    if mon_clicked and on_screen_click is not None:
        on_screen_click()

    # Outer ambient glow + deep celestial monitor glass
    dl.add_rect_filled(
        imgui.ImVec2(mx0 - 5, my0 - 5),
        imgui.ImVec2(mx1 + 5, my1 + 5),
        u32(*GOLD_WARM if mon_hov else TEAL_GLOW, 0.15 if mon_hov else 0.09),
        12.0,
    )
    dl.add_rect_filled(imgui.ImVec2(mx0, my0), imgui.ImVec2(mx1, my1), u32(0.02, 0.08, 0.17, 0.80), 9.0)

    # Subtle starry horizon grid lines inside the mini monitor
    grid_c = u32(*TEAL_GLOW, 0.06)
    dl.add_line(imgui.ImVec2(mx0 + mw * 0.5, my0 + 5), imgui.ImVec2(mx0 + mw * 0.5, my1 - 5), grid_c, 1.0)
    dl.add_line(imgui.ImVec2(mx0 + 5, my0 + mh * 0.5), imgui.ImVec2(mx1 - 5, my0 + mh * 0.5), grid_c, 1.0)

    edge = tb.edge if tb else "right"
    prog = tb.progress if tb else 1.0
    bar_t = 12.5 * max(0.58, min(1.0, taskbar_thickness_pct))

    wx0, wy0, wx1, wy1 = mx0 + 7, my0 + 7, mx1 - 7, my1 - 7
    reserve_frac = (
        1.0
        if not (snap.enabled and expand_work_area)
        else (prog if reveal_mode == "dodge" else 0.0)
    )
    if reserve_frac > 0.01:
        inset = bar_t * reserve_frac
        if edge == "left":
            wx0 += inset
        elif edge == "right":
            wx1 -= inset
        elif edge == "top":
            wy0 += inset
        else:
            wy1 -= inset
    dl.add_rect_filled(imgui.ImVec2(wx0, wy0), imgui.ImVec2(wx1, wy1), u32(*TEAL_GLOW, 0.07), 5.0)
    dl.add_rect(imgui.ImVec2(wx0, wy0), imgui.ImVec2(wx1, wy1), u32(*TEAL_GLOW, 0.26), rounding=5.0, thickness=1.0)

    # Live 240Hz normalized desktop cursor coordinates!
    cx_live, cy_live = live_cursor_pos
    nx = max(0.02, min(0.98, (cx_live - mon_left) / max(1, mon_w)))
    ny = max(0.03, min(0.97, (cy_live - mon_top) / max(1, mon_h)))
    dot_x = mx0 + nx * mw
    dot_y = my0 + ny * mh

    # Real-time proximity to docked edge for progressive golden edge bar & magnetic energy arc!
    if tb:
        dist_px = compute_edge_distance(live_cursor_pos, tb.mon_full, edge)
    else:
        dist_px = int((1.0 - nx) * mon_w) if edge == "right" else 400
    raw_prox = max(0.0, min(1.0, 1.0 - dist_px / 360.0))
    k_p = 1.0 - math.exp(-18.0 * dt_clamped)
    fx.stage_edge_prox_smooth += (raw_prox - fx.stage_edge_prox_smooth) * k_p
    e_prox = fx.stage_edge_prox_smooth

    # Trigger hotzone shimmer band
    tz = max(3.0, min(12.0, trigger_zone_px * 0.60))
    tz_c = u32(*GOLD_WARM, 0.18 + 0.22 * e_prox + 0.08 * math.sin(t_now * 4.2))
    if edge == "left":
        dl.add_rect_filled(imgui.ImVec2(mx0, my0), imgui.ImVec2(mx0 + tz, my1), tz_c, 2.0)
    elif edge == "right":
        dl.add_rect_filled(imgui.ImVec2(mx1 - tz, my0), imgui.ImVec2(mx1, my1), tz_c, 2.0)
    elif edge == "top":
        dl.add_rect_filled(imgui.ImVec2(mx0, my0), imgui.ImVec2(mx1, my0 + tz), tz_c, 2.0)
    else:
        dl.add_rect_filled(imgui.ImVec2(mx0, my1 - tz), imgui.ImVec2(mx1, my1), tz_c, 2.0)

    # Taskbar Capsule OR Living Sunlit Willow-Catkin Edge Light!
    if prog > 0.03:
        vis_d = max(2.5, bar_t * prog)
        vertical_b = edge in ("left", "right")
        full_px = mon_h if vertical_b else mon_w
        span_ui = mh if vertical_b else mw
        len_ratio = max(0.40, min(1.0, taskbar_length_pct))
        cap_ratio = (
            max(0.30, len_ratio - (2.0 * max(0, length_inset_px)) / max(400.0, float(full_px)))
            if floating_rounded
            else len_ratio
        )
        ins = max(2.5 if floating_rounded else 1.5, (span_ui * (1.0 - cap_ratio)) * 0.5)
        r_b = 5.0 if floating_rounded else 1.8
        if edge == "right":
            b0, b1 = imgui.ImVec2(mx1 - vis_d - 1.5, my0 + ins), imgui.ImVec2(mx1 - 1.5, my1 - ins)
        elif edge == "left":
            b0, b1 = imgui.ImVec2(mx0 + 1.5, my0 + ins), imgui.ImVec2(mx0 + 1.5 + vis_d, my1 - ins)
        elif edge == "top":
            b0, b1 = imgui.ImVec2(mx0 + ins, my0 + 1.5), imgui.ImVec2(mx1 - ins, my0 + 1.5 + vis_d)
        else:
            b0, b1 = imgui.ImVec2(mx0 + ins, my1 - vis_d - 1.5), imgui.ImVec2(mx1 - ins, my1 - 1.5)
        dl.add_rect_filled(b0, b1, u32(*GOLD_WARM, 0.82 * prog), r_b)
        if floating_rounded:
            dl.add_rect(b0, b1, u32(*GOLD_BRIGHT, 0.95 * prog), rounding=r_b, thickness=1.2)
    elif edge_glow_enabled and snap.enabled:
        # Soft Tyndall Edge Mist + Drifting Miniature Willow-Catkin Wisps!
        vertical_e = edge in ("left", "right")
        span_len = mh if vertical_e else mw
        cur_frac = (ny if vertical_e else nx) if glow_follow_cursor else 0.5
        target_c = 0.5 + (cur_frac - 0.5) * min(1.0, e_prox * 1.35)
        fx.stage_glow_center_smooth += (target_c - fx.stage_glow_center_smooth) * k_p

        mist_len = span_len * (0.24 + 0.50 * (e_prox ** 1.1))
        bar_a = (0.30 + 0.08 * math.sin(t_now * 2.1)) * (1.0 - e_prox) + 0.95 * e_prox
        c_px = fx.stage_glow_center_smooth * span_len
        s0 = max(4.0, min(span_len - mist_len - 4.0, c_px - mist_len * 0.5))
        s1 = s0 + mist_len

        if edge == "right":
            gx, sgn = mx1 - 1.6, -1.0
            p_a, p_b = imgui.ImVec2(gx, my0 + s0), imgui.ImVec2(gx, my0 + s1)
        elif edge == "left":
            gx, sgn = mx0 + 1.6, 1.0
            p_a, p_b = imgui.ImVec2(gx, my0 + s0), imgui.ImVec2(gx, my0 + s1)
        elif edge == "top":
            gy, sgn = my0 + 1.6, 1.0
            p_a, p_b = imgui.ImVec2(mx0 + s0, gy), imgui.ImVec2(mx0 + s1, gy)
        else:
            gy, sgn = my1 - 1.6, -1.0
            p_a, p_b = imgui.ImVec2(mx0 + s0, gy), imgui.ImVec2(mx0 + s1, gy)

        # Feathered Tyndall rim haze + 1px gossamer silk thread
        dl.add_line(p_a, p_b, u32(*GOLD_WARM, 0.16 * bar_a), 5.5 + 5.5 * e_prox)
        dl.add_line(p_a, p_b, u32(1.0, 0.98, 0.88, 0.52 * bar_a), 1.15)

        # 10 drifting backlit willow-catkin wisps floating inward from the screen bezel!
        n_wisps = 4 + int(round(6 * e_prox))
        for wi in range(n_wisps):
            ph = wi * 1.93
            drift_u = ((wi / 10.0) - t_now * (0.045 + 0.015 * (wi % 3)) + 0.03 * math.sin(t_now * 1.7 + ph)) % 1.0
            pos_s = s0 + drift_u * mist_len
            loft = (1.8 + (2.5 + 9.5 * e_prox) * (0.5 + 0.5 * math.sin(t_now * 1.3 + ph * 1.4))) * sgn
            fade_w = math.sin(drift_u * math.pi) * bar_a
            if fade_w <= 0.04:
                continue
            wx_p = (gx + loft) if vertical_e else (mx0 + pos_s)
            wy_p = (my0 + pos_s) if vertical_e else (gy + loft)
            wpt = imgui.ImVec2(wx_p, wy_p)
            r_w = 1.3 + 0.8 * (wi % 2) + 0.7 * e_prox
            dl.add_circle_filled(wpt, r_w * 2.2, u32(*GOLD_WARM, 0.22 * fade_w), 8)
            dl.add_circle_filled(wpt, r_w * 0.85, u32(1.0, 0.99, 0.90, 0.88 * fade_w), 8)
            # Delicate gossamer fiber plumes on hero catkins
            if wi % 2 == 0:
                ang_w = t_now * 0.9 + ph
                fx_d, fy_d = math.cos(ang_w) * (r_w * 2.1), math.sin(ang_w) * (r_w * 2.1)
                dl.add_line(
                    imgui.ImVec2(wx_p - fx_d, wy_p - fy_d),
                    imgui.ImVec2(wx_p + fx_d, wy_p + fy_d),
                    u32(1.0, 0.98, 0.88, 0.45 * fade_w),
                    0.9,
                )

    # Record 240Hz Meteor Trail & Shedding Micro-Sparks inside Mini Monitor!
    lnx, lny = fx.last_stage_norm
    move_d = math.hypot((nx - lnx) * mw, (ny - lny) * mh)
    if move_d >= 0.75:
        fx.stage_trail.append((nx, ny, t_now))
        fx.last_stage_norm = (nx, ny)
        # Shed twinkling golden stardust sparks when streaking across screen!
        if move_d > 2.2 and len(fx.stage_sparks) < 36:
            ang = random.uniform(0.0, math.tau)
            spd = random.uniform(8.0, 26.0)
            fx.stage_sparks.append(
                _DustMote(
                    x=nx,
                    y=ny,
                    vx=(math.cos(ang) * spd) / max(40.0, mw),
                    vy=(math.sin(ang) * spd) / max(40.0, mh),
                    size=random.uniform(1.0, 2.1),
                    phase=0.0,
                    life=random.uniform(0.18, 0.38),
                )
            )

    while fx.stage_trail and (t_now - fx.stage_trail[0][2]) > 0.34:
        fx.stage_trail.popleft()

    # Render Shedding Meteor Stardust Micro-Sparks
    if fx.stage_sparks:
        alive_sp: list[_DustMote] = []
        for sp in fx.stage_sparks:
            sp.life -= dt_clamped
            if sp.life <= 0.0:
                continue
            sp.x = max(0.02, min(0.98, sp.x + sp.vx * dt_clamped))
            sp.y = max(0.03, min(0.97, sp.y + sp.vy * dt_clamped))
            sp.vx *= 0.92
            sp.vy *= 0.92
            sa = min(1.0, sp.life * 3.0)
            spt = imgui.ImVec2(mx0 + sp.x * mw, my0 + sp.y * mh)
            dl.add_circle_filled(spt, sp.size * 1.7, u32(*TEAL_GLOW, 0.25 * sa), 6)
            dl.add_circle_filled(spt, sp.size, u32(*GOLD_BRIGHT, 0.90 * sa), 6)
            alive_sp.append(sp)
        fx.stage_sparks = alive_sp

    # Render Blazing 3-Layer Tapered Meteor Comet Tail!
    n_tr = len(fx.stage_trail)
    if n_tr >= 1:
        pts_tr = [(mx0 + px * mw, my0 + py * mh, pt_t) for px, py, pt_t in fx.stage_trail]
        pts_tr.append((dot_x, dot_y, t_now))
        m_cnt = len(pts_tr)
        for i in range(m_cnt - 1):
            x0, y0, _ = pts_tr[i]
            x1, y1, t1 = pts_tr[i + 1]
            if abs(x1 - x0) < 0.05 and abs(y1 - y0) < 0.05:
                continue
            age_f = 1.0 - min(1.0, (t_now - t1) / 0.34)
            seg_f = (i + 1) / max(1, m_cnt - 1)
            w_f = (age_f ** 1.15) * (seg_f ** 1.25)
            if w_f <= 0.015:
                continue
            p0_i = imgui.ImVec2(x0, y0)
            p1_i = imgui.ImVec2(x1, y1)
            # Layer 1: Wide Turquoise-Cyan Nebula Wake
            dl.add_line(p0_i, p1_i, u32(*TEAL_GLOW, 0.24 * w_f), 8.6 * seg_f + 1.0)
            # Layer 2: Warm Van Gogh Gold Plasma Tail
            dl.add_line(p0_i, p1_i, u32(*GOLD_WARM, 0.62 * w_f), 4.5 * seg_f + 0.6)
            # Layer 3: Incandescent Ivory-White Starlight Core Filament
            dl.add_line(p0_i, p1_i, u32(1.0, 0.98, 0.88, 0.95 * w_f), 1.9 * seg_f + 0.3)

    # Subtle watermark label behind meteor head
    res_txt = f"{mon_w}×{mon_h} · {EDGE_LABELS_ZH.get(edge, edge)}停靠"
    rsz = imgui.calc_text_size(res_txt)
    draw_shadow_text(
        dl,
        imgui.ImVec2(mx0 + (mw - rsz.x) * 0.5, my0 + (mh - rsz.y) * 0.5),
        res_txt,
        u32(*TEXT_IVORY, 0.68),
    )

    # Blazing 4-Point Starflare Meteor Cursor Head!
    c_dot = imgui.ImVec2(dot_x, dot_y)
    flare_boost = 1.0 + 0.38 * e_prox
    dl.add_circle_filled(c_dot, (8.5 + 2.0 * math.sin(t_now * 6.0)) * flare_boost, u32(*TEAL_GLOW, 0.18), 16)
    dl.add_circle_filled(c_dot, 5.2 * flare_boost, u32(*GOLD_WARM, 0.45), 14)
    draw_four_point_spark(dl, dot_x, dot_y, 6.8 * flare_boost, u32(1.0, 0.97, 0.82, 0.98), t_now * 1.8)
    dl.add_circle_filled(c_dot, 2.2, u32(1.0, 1.0, 0.96, 1.0), 10)

    dl.add_rect(
        imgui.ImVec2(mx0, my0),
        imgui.ImVec2(mx1, my1),
        u32(*GOLD_BRIGHT, 0.76 if mon_hov else (0.46 + 0.32 * e_prox)),
        rounding=9.0,
        thickness=1.5,
    )

    clicked_edge: str | None = None
    specs = [
        ("top", "顶部", mx0 + mw * 0.5 - 28, pos.y + 1, 56, 22),
        ("bottom", "底部", mx0 + mw * 0.5 - 28, pos.y + stage_h - 23, 56, 22),
        ("left", "左侧", pos.x + 6, my0 + mh * 0.5 - 12, 52, 24),
        ("right", "右侧", pos.x + width - 58, my0 + mh * 0.5 - 12, 52, 24),
    ]
    for e_key, e_lbl, bx, by, bw, bh in specs:
        imgui.set_cursor_screen_pos(imgui.ImVec2(bx, by))
        hit = imgui.invisible_button(f"##sm_e_{e_key}", imgui.ImVec2(bw, bh))
        hov = imgui.is_item_hovered()
        if hov:
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
            hl_col = u32(*GOLD_BRIGHT, 0.88)
            if e_key == "top":
                dl.add_line(imgui.ImVec2(mx0 + 6, my0), imgui.ImVec2(mx1 - 6, my0), hl_col, 2.8)
            elif e_key == "bottom":
                dl.add_line(imgui.ImVec2(mx0 + 6, my1), imgui.ImVec2(mx1 - 6, my1), hl_col, 2.8)
            elif e_key == "left":
                dl.add_line(imgui.ImVec2(mx0, my0 + 6), imgui.ImVec2(mx0, my1 - 6), hl_col, 2.8)
            else:
                dl.add_line(imgui.ImVec2(mx1, my0 + 6), imgui.ImVec2(mx1, my1 - 6), hl_col, 2.8)

        act = e_key == edge
        bg = u32(0.24, 0.22, 0.14, 0.80) if act else u32(0.05, 0.14, 0.24, 0.74 if hov else 0.50)
        bd = u32(*GOLD_BRIGHT, 0.92) if (act or hov) else u32(*TEAL_GLOW, 0.32)
        dl.add_rect_filled(imgui.ImVec2(bx, by), imgui.ImVec2(bx + bw, by + bh), bg, 9.0)
        dl.add_rect(imgui.ImVec2(bx, by), imgui.ImVec2(bx + bw, by + bh), bd, rounding=9.0, thickness=1.15)
        lsz = imgui.calc_text_size(e_lbl)
        draw_shadow_text(
            dl,
            imgui.ImVec2(bx + (bw - lsz.x) * 0.5, by + (bh - lsz.y) * 0.5),
            e_lbl,
            u32(*GOLD_BRIGHT if act else TEXT_IVORY, 0.96),
        )
        if hov:
            imgui.set_tooltip(f"点击切换 Win11 26H2 原生停靠位置至{e_lbl}")
        if hit and not act:
            clicked_edge = e_key

    imgui.set_cursor_screen_pos(imgui.ImVec2(pos.x, pos.y + stage_h + 4.0))
    imgui.dummy(imgui.ImVec2(0.0, 0.0))
    return clicked_edge


def draw_starry_easing_curve(
    easing_kind: str, duration_ms: int, width: float, t_now: float, height: float = 52.0
) -> None:
    pos = imgui.get_cursor_screen_pos()
    dl = imgui.get_window_draw_list()
    h = height
    p1 = imgui.ImVec2(pos.x + width, pos.y + h)
    dl.add_rect_filled(pos, p1, u32(0.03, 0.10, 0.18, 0.55), 10.0)
    dl.add_rect(pos, p1, u32(*TEAL_GLOW, 0.25), rounding=10.0, thickness=1.0)

    px, py = 12.0, 10.0
    pw, ph = max(20.0, width - px * 2), max(12.0, h - py * 2)
    pts = [
        imgui.ImVec2(pos.x + px + (i / 36.0) * pw, p1.y - py - apply_easing(i / 36.0, easing_kind) * ph)
        for i in range(37)
    ]
    dl.add_polyline(pts, u32(*GOLD_WARM, 0.92), 2.0, 0)
    dur_s = max(0.06, duration_ms / 1000.0)
    u = min(1.0, (t_now % (dur_s + 0.7)) / dur_s)
    v = apply_easing(u, easing_kind)
    orb = imgui.ImVec2(pos.x + px + u * pw, p1.y - py - v * ph)
    dl.add_circle_filled(orb, 7.0, u32(*GOLD_WARM, 0.30), 14)
    dl.add_circle_filled(orb, 3.6, u32(*GOLD_BRIGHT, 1.0), 12)

    imgui.dummy(imgui.ImVec2(width, h + 4.0))


def draw_starry_frame_graph(
    dl, x0: float, y0: float, w: float, h: float, history: tuple[float, ...] | list[float]
) -> None:
    n = len(history)
    if n < 2:
        return
    inv_n = 1.0 / (n - 1)
    pts = [
        imgui.ImVec2(x0 + i * inv_n * w, y0 + h - max(0.0, min(1.0, v)) * h)
        for i, v in enumerate(history)
    ]
    dl.add_polyline(pts, u32(*GOLD_WARM, 0.55), 1.4, 0)
    dl.add_circle_filled(pts[-1], 2.5, u32(*GOLD_BRIGHT, 0.90), 8)
