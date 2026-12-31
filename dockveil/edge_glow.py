from __future__ import annotations

import ctypes
import math
import random
import time
from ctypes import wintypes
from dataclasses import dataclass

import numpy as np

from .win32_api import (
    Box,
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
    gdi32,
    kernel32,
    user32,
)

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
BI_RGB = 0
DIB_RGB_COLORS = 0

SUBPIX_STEPS = 4  # Quarter-pixel (0.25px) pre-baked subpixel table for silky slow drift!


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", ctypes.c_WORD if hasattr(wintypes, "c_WORD") else wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


user32.CreateWindowExW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND

user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL

user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC

user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int

user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND,
    wintypes.HDC,
    ctypes.POINTER(POINT),
    ctypes.POINTER(SIZE),
    wintypes.HDC,
    ctypes.POINTER(POINT),
    wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION),
    wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC

gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL

gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ

gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(BITMAPINFO),
    ctypes.c_uint,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP

kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE


# =============================================================================
# Pre-Baked Multi-Depth Willow-Catkin (柳絮) & Bokeh Optical Stamp Bank
# =============================================================================
# Each entry in `_STAMP_BANK` is a tuple `(size, halo_subpix, core_subpix)` where
# `halo_subpix` and `core_subpix` have shape `(SUBPIX_STEPS, SUBPIX_STEPS, size, size)`:
#   - `halo`: soft translucent cottony down cloud / optical bokeh aura
#   - `core`: backlit warm-ivory gossamer silk fibers (柳絮纤毛) & tiny seed glint
_STAMP_BANK: list[tuple[int, np.ndarray, np.ndarray]] | None = None
# Species index ranges inside `_STAMP_BANK`:
#   0..7   : Hero feathery willow-catkin tufts (8 rotation phases -> smooth mid-air tumbling!)
#   8..13  : Parachute gossamer V-plume wisps (6 rotation phases)
#   14     : Soft photographic out-of-focus macro bokeh ring
#   15     : Tiny radiant floating sunlit spore / micro-fluff


def _bake_subpix_stamp(
    size: int,
    fn,
) -> tuple[int, np.ndarray, np.ndarray]:
    """Evaluate stamp ONCE on a 4x supersampled grid and stride-slice into (4, 4, size, size) (~12ms total!)."""
    hi_n = size * SUBPIX_STEPS
    grid = (np.arange(hi_n, dtype=np.float32) - (hi_n - SUBPIX_STEPS) * 0.5) / float(SUBPIX_STEPS)
    yy, xx = np.meshgrid(grid, grid, indexing="ij")
    h_hi, c_hi = fn(xx, yy)
    h_hi = np.clip(h_hi, 0.0, 1.0).astype(np.float32)
    c_hi = np.clip(c_hi, 0.0, 1.0).astype(np.float32)
    halo_bank = np.empty((SUBPIX_STEPS, SUBPIX_STEPS, size, size), dtype=np.float32)
    core_bank = np.empty((SUBPIX_STEPS, SUBPIX_STEPS, size, size), dtype=np.float32)
    for sy in range(SUBPIX_STEPS):
        # Subpixel shift +sy/4 corresponds to sampling index (SUBPIX_STEPS - 1 - sy) or reversed offset
        iy = (SUBPIX_STEPS - sy) % SUBPIX_STEPS
        for sx in range(SUBPIX_STEPS):
            ix = (SUBPIX_STEPS - sx) % SUBPIX_STEPS
            halo_bank[sy, sx] = h_hi[iy::SUBPIX_STEPS, ix::SUBPIX_STEPS]
            core_bank[sy, sx] = c_hi[iy::SUBPIX_STEPS, ix::SUBPIX_STEPS]
    return (size, halo_bank, core_bank)


def _get_catkin_stamp_bank() -> list[tuple[int, np.ndarray, np.ndarray]]:
    """Pre-bake 16 quarter-pixel-interpolated willow-catkin & bokeh stamps ONCE (~9ms)."""
    global _STAMP_BANK
    if _STAMP_BANK is not None:
        return _STAMP_BANK

    bank: list[tuple[int, np.ndarray, np.ndarray]] = []

    # 1. Hero Feathery Willow-Catkin Tufts (8 rotation phases, 27x27):
    #    Cottony translucent puff + 10 curved gossamer silk hairs + tiny sunlit seed knot!
    hair_specs = [
        (0.00, 10.6, 0.34),
        (0.58, 9.2, -0.28),
        (1.18, 11.2, 0.40),
        (1.82, 8.4, -0.22),
        (2.44, 10.4, 0.32),
        (3.05, 9.8, -0.36),
        (3.68, 11.0, 0.26),
        (4.28, 8.6, -0.30),
        (4.95, 10.2, 0.38),
        (5.60, 9.0, -0.25),
    ]
    t_steps = np.linspace(0.08, 1.0, 16, dtype=np.float32)

    for rot_i in range(8):
        rot = rot_i * (math.tau / 8.0)

        def _make_tuft(dx: np.ndarray, dy: np.ndarray, _rot: float = rot):
            r2 = dx * dx + dy * dy
            r = np.sqrt(r2)
            # Soft asymmetric cottonwood fluff aura
            ex_dx = dx * math.cos(_rot) + dy * math.sin(_rot)
            ex_dy = -dx * math.sin(_rot) + dy * math.cos(_rot)
            ell_r = np.sqrt((ex_dx * 0.86) ** 2 + (ex_dy * 1.12) ** 2)
            halo = np.exp(-((ell_r / 5.4) ** 1.75)) * 0.48 + np.exp(-((r / 9.2) ** 2.0)) * 0.16

            # Delicate curved gossamer silk hairs radiating & curling gently at tips
            fibers = np.zeros_like(dx)
            for base_a, h_len, bend in hair_specs:
                ang = base_a + _rot + bend * (t_steps ** 1.55)
                pts_x = np.cos(ang) * (h_len * t_steps)
                pts_y = np.sin(ang) * (h_len * t_steps)
                # Tapered silk filament profile: airy & gossamer-thin (~0.68px sigma)
                weights = ((1.0 - t_steps) ** 0.58) * (0.35 + 0.65 * np.sqrt(t_steps))
                dd2 = (dx[..., None] - pts_x) ** 2 + (dy[..., None] - pts_y) ** 2
                strand = np.max(np.exp(-dd2 / (2.0 * (0.68 ** 2))) * weights, axis=-1)
                fibers = np.maximum(fibers, strand)

            # Tiny backlit seed/silk knot slightly offset beneath puff center
            sx = 0.85 * math.cos(_rot + 1.4)
            sy = 0.85 * math.sin(_rot + 1.4)
            seed = np.exp(-(((dx - sx) ** 2 + (dy - sy) ** 2) / (2.0 * (1.22 ** 2)))) * 0.96

            core = np.clip(fibers * 0.78 + seed, 0.0, 1.0)
            halo_out = np.clip(halo + fibers * 0.28, 0.0, 1.0)
            return halo_out, core

        bank.append(_bake_subpix_stamp(27, _make_tuft))

    # 2. Parachute Gossamer Plume Wisps (6 rotation phases, 21x21):
    #    6 sweeping upward silk plumes fanning out from a tiny glowing seed!
    fan_offsets = [(-0.82, 8.8, -0.25), (-0.48, 9.6, -0.14), (-0.16, 10.0, -0.05),
                   (0.17, 9.8, 0.06), (0.50, 9.3, 0.16), (0.84, 8.5, 0.26)]
    t_fan = np.linspace(0.0, 1.0, 15, dtype=np.float32)

    for rot_i in range(6):
        rot = -math.pi * 0.5 + (rot_i - 2.5) * 0.36

        def _make_plume(dx: np.ndarray, dy: np.ndarray, _rot: float = rot):
            ax_x = -math.cos(_rot) * 3.4
            ax_y = -math.sin(_rot) * 3.4
            fibers = np.zeros_like(dx)
            for d_ang, p_len, p_bend in fan_offsets:
                ang = _rot + d_ang + p_bend * (t_fan ** 1.5)
                px = ax_x + np.cos(ang) * (p_len * t_fan)
                py = ax_y + np.sin(ang) * (p_len * t_fan)
                w_f = (1.0 - t_fan * 0.75) * (0.30 + 0.70 * np.sqrt(np.maximum(0.02, t_fan)))
                dd2 = (dx[..., None] - px) ** 2 + (dy[..., None] - py) ** 2
                fibers = np.maximum(fibers, np.max(np.exp(-dd2 / (2.0 * (0.65 ** 2))) * w_f, axis=-1))

            seed_d2 = (dx - ax_x) ** 2 + (dy - ax_y) ** 2
            seed = np.exp(-(seed_d2 / (2.0 * (1.08 ** 2)))) * 0.94
            r2 = dx * dx + dy * dy
            halo = np.exp(-(r2 / (2.0 * (4.1 ** 2)))) * 0.38 + fibers * 0.26
            core = np.clip(fibers * 0.80 + seed, 0.0, 1.0)
            return halo, core

        bank.append(_bake_subpix_stamp(21, _make_plume))

    # 3. Dreamy Out-of-Focus Macro Camera Bokeh Orb (19x19):
    #    Soft airy lens-bokeh disc with subtle luminous rim (gives genuine 3D optical depth!)
    def _make_bokeh(dx: np.ndarray, dy: np.ndarray):
        r = np.sqrt(dx * dx + dy * dy)
        disc = np.clip((6.8 - r) / 2.2, 0.0, 1.0) * 0.26
        rim = np.exp(-(((r - 5.4) / 1.35) ** 2)) * 0.32
        soft_center = np.exp(-((r / 3.8) ** 2)) * 0.14
        halo = np.clip(disc + rim + soft_center, 0.0, 1.0)
        core = rim * 0.30
        return halo, core

    bank.append(_bake_subpix_stamp(19, _make_bokeh))

    # 4. Tiny Twinkling Sunlit Micro-Fluff / Spore (11x11):
    def _make_mote(dx: np.ndarray, dy: np.ndarray):
        r2 = dx * dx + dy * dy
        halo = np.exp(-(r2 / (2.0 * (2.35 ** 2)))) * 0.62
        core = np.exp(-(r2 / (2.0 * (0.92 ** 2)))) * 0.98
        return halo, core

    bank.append(_bake_subpix_stamp(11, _make_mote))

    _STAMP_BANK = bank
    return bank


@dataclass(slots=True)
class _CatkinMote:
    u: float          # Position along edge canvas [0.0 .. 1.0]
    depth: float      # Distance inward from screen bezel [0.0 .. 1.0 of active loft]
    vu: float         # Breeze velocity along edge (px/s)
    vd: float         # Drift velocity inward/outward (px/s)
    kind: int         # 0=Hero Willow Tuft, 1=Parachute Plume, 2=Macro Bokeh, 3=Micro Spore
    phase: float      # Individual pendulum flutter & twinkle phase
    spin_phase: float # Continuous rotation phase for tumbling silk hairs
    spin_speed: float # Tumble angular velocity
    lum_gain: float   # Intrinsic brightness multiplier


class EdgeGlowOverlay:
    """
    Living Sunlit Willow-Catkin (晨晖柳絮 · 丁达尔浮尘) Edge Light Overlay:
      - Replaces rigid neon bars with an organic, feathered Tyndall sunbeam veil,
        diagonal light shafts, 1px undulating silk caustics, and 36 floating backlit
        multi-fiber willow-catkin wisps across 3 optical depth-of-field layers!
      - Interactive cursor air-wake physics: moving the mouse near the edge gently
        blows and swirls nearby willow catkins like a real spring breeze.
      - Zero per-frame GDI handle churn (single persistent pre-allocated DIBSection, ~0.22ms/frame).
    """

    def __init__(self) -> None:
        self.hwnd: int = 0
        self._visible: bool = False
        self._mem_dc: int = 0
        self._hbmp: int = 0
        self._old_bmp: int = 0
        self._bits_ptr: int = 0
        self._dib_w: int = 0
        self._dib_h: int = 0

        self._smooth_pos: float | None = None
        self._smooth_prox: float = 0.0
        self._last_t: float = 0.0
        self._last_idle_draw: float = 0.0
        self._last_cursor: tuple[int, int] | None = None
        self._breeze_along: float = 0.0
        self._breeze_inward: float = 0.0

        self._halo_buf: np.ndarray | None = None
        self._core_buf: np.ndarray | None = None
        self._bgra_buf: np.ndarray | None = None

        self._motes: list[_CatkinMote] = []
        self._init_motes()

    def _init_motes(self) -> None:
        rng = random.Random(20260415)
        self._motes.clear()
        # 36 layered particles: 11 Hero Willow Tufts, 9 Parachute Plumes, 7 Bokeh Orbs, 9 Micro Spores
        kinds = [0] * 11 + [1] * 9 + [2] * 7 + [3] * 9
        rng.shuffle(kinds)
        for i, k in enumerate(kinds):
            self._motes.append(
                _CatkinMote(
                    u=(i + rng.uniform(0.15, 0.85)) / len(kinds),
                    depth=rng.uniform(0.06, 0.92),
                    vu=rng.uniform(-14.0, -4.5) if rng.random() < 0.68 else rng.uniform(4.0, 12.0),
                    vd=rng.uniform(-5.5, 5.5),
                    kind=k,
                    phase=rng.uniform(0.0, math.tau),
                    spin_phase=rng.uniform(0.0, 8.0),
                    spin_speed=rng.uniform(-1.35, 1.35),
                    lum_gain=rng.uniform(0.72, 1.15),
                )
            )

    def _free_dib(self) -> None:
        if self._mem_dc:
            if self._old_bmp:
                gdi32.SelectObject(self._mem_dc, self._old_bmp)
                self._old_bmp = 0
            if self._hbmp:
                gdi32.DeleteObject(self._hbmp)
                self._hbmp = 0
            gdi32.DeleteDC(self._mem_dc)
            self._mem_dc = 0
        self._bits_ptr = 0
        self._dib_w = 0
        self._dib_h = 0
        self._halo_buf = None
        self._core_buf = None
        self._bgra_buf = None

    def _ensure_dib(self, w: int, h: int) -> bool:
        if self._mem_dc and self._bits_ptr and self._dib_w == w and self._dib_h == h:
            return True
        self._free_dib()
        screen_dc = user32.GetDC(None)
        if not screen_dc:
            return False
        try:
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            if not mem_dc:
                return False
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h  # top-down DIB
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
            self._old_bmp = int(gdi32.SelectObject(mem_dc, hbmp) or 0)
            self._mem_dc = int(mem_dc)
            self._hbmp = int(hbmp)
            self._bits_ptr = int(bits_ptr.value)
            self._dib_w = w
            self._dib_h = h
            self._halo_buf = np.zeros((h, w), dtype=np.float32)
            self._core_buf = np.zeros((h, w), dtype=np.float32)
            self._bgra_buf = np.empty((h, w, 4), dtype=np.uint8)
            return True
        finally:
            user32.ReleaseDC(None, screen_dc)

    def _ensure_window(self) -> int:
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
                "DockVeilEdgeGlow",
                WS_POPUP,
                0,
                0,
                8,
                8,
                None,
                None,
                hinst,
                None,
            )
            or 0
        )
        self._visible = False
        return self.hwnd

    def hide(self) -> None:
        if self.hwnd and self._visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self._visible = False

    def destroy(self) -> None:
        self._free_dib()
        if self.hwnd:
            try:
                user32.DestroyWindow(self.hwnd)
            except Exception:
                pass
            self.hwnd = 0
            self._visible = False

    def _render_willow_frame(
        self,
        w: int,
        h: int,
        edge: str,
        rgb: tuple[int, int, int],
        thickness: int,
        prox: float,
        cursor_frac: float,
        dt: float,
        t_now: float,
    ) -> None:
        halo_buf = self._halo_buf
        core_buf = self._core_buf
        bgra = self._bgra_buf
        if halo_buf is None or core_buf is None or bgra is None:
            return

        vertical = edge in ("left", "right")
        span = h if vertical else w
        band = w if vertical else h

        # =====================================================================
        # 1. Soft Tyndall Sunbeam Mist & Undulating Gossamer Rim Silk (NO boxes!)
        # =====================================================================
        u_vec = np.linspace(0.0, 1.0, span, dtype=np.float32)
        # Longitudinal spotlight envelope centered smoothly around approaching cursor (clamp >= 0 against float32 sin(pi) < 0!)
        end_feather = np.maximum(0.0, np.sin(u_vec * math.pi)) ** 1.35
        beam_sigma = 0.34 - 0.13 * prox
        spot_vec = np.exp(-0.5 * (((u_vec - cursor_frac) / max(0.11, beam_sigma)) ** 2))
        # Diagonal drifting Tyndall sunbeam shafts filtering across the edge!
        shafts = (
            0.74
            + 0.16 * np.sin(u_vec * 17.0 - t_now * 1.15)
            + 0.10 * np.cos(u_vec * 29.0 + t_now * 0.78)
        )
        long_mist = end_feather * ((0.24 * (1.0 - prox) + (0.35 + 0.65 * prox) * spot_vec)) * shafts

        # Inward exponential mist decay from the screen edge (zero sharp boundary!)
        d_idx = np.arange(band, dtype=np.float32)
        if edge in ("right", "bottom"):
            d_from_edge = (band - 1.0) - d_idx
        else:
            d_from_edge = d_idx

        mist_spread = (5.5 + thickness * 1.35) * (0.48 + 0.92 * prox)
        inward_mist = np.exp(-d_from_edge / max(3.5, mist_spread)) * (0.14 + 0.32 * prox)
        # Delicate 1.2px gossamer silk rim thread breathing softly right on the bezel
        silk_rim_inward = np.exp(-((d_from_edge / max(1.0, 0.85 + 0.18 * thickness)) ** 1.85))
        silk_wave = (
            0.55
            + 0.45 * np.sin(u_vec * 23.0 + t_now * 1.9) * np.cos(u_vec * 11.0 - t_now * 1.2)
        )
        long_silk = end_feather * (0.16 + 0.72 * (spot_vec ** 1.35) * (0.35 + 0.65 * prox)) * silk_wave

        if vertical:
            np.multiply(long_mist[:, None], inward_mist[None, :], out=halo_buf)
            np.multiply(long_silk[:, None], silk_rim_inward[None, :], out=core_buf)
        else:
            np.multiply(inward_mist[:, None], long_mist[None, :], out=halo_buf)
            np.multiply(silk_rim_inward[:, None], long_silk[None, :], out=core_buf)

        # =====================================================================
        # 2. Living Aerodynamic Willow-Catkin (柳絮) Particles & Optical Bokeh
        # =====================================================================
        stamps = _get_catkin_stamp_bank()
        # Active loft depth: sleeping catkins hover near the rim; approaching cursor lofts them out into space!
        max_loft = max(14.0, (band - 13.0) * (0.28 + 0.72 * (prox ** 0.75)))
        # When sleeping far away, render fewer, softer catkins; as cursor nears, all 36 awaken!
        active_count = 12 + int(round((len(self._motes) - 12) * min(1.0, prox * 1.35)))

        breeze_u = self._breeze_along
        breeze_d = self._breeze_inward

        for idx in range(active_count):
            m = self._motes[idx]
            # Weightless pendulum air-flutter (real parachute sway of willow catkins!)
            sway_u = math.sin(t_now * 1.65 + m.phase) * (7.5 + 11.0 * prox)
            sway_d = math.cos(t_now * 1.25 + m.phase * 1.37) * (3.2 + 7.5 * prox)

            # Local aerodynamic coupling to cursor breeze wake (strongest near cursor!)
            du_cur = m.u - cursor_frac
            wake_w = math.exp(-0.5 * ((du_cur / 0.22) ** 2)) * (0.25 + 0.75 * prox)
            # Gentle curl eddy: cursor pushing toward edge swirls catkins outward & aside!
            eddy_u = (1.0 if du_cur >= 0.0 else -1.0) * abs(breeze_d) * 0.45 * wake_w
            eff_vu = m.vu + sway_u + (breeze_u * 0.55 + eddy_u) * wake_w
            eff_vd = m.vd * 0.45 + sway_d + (abs(breeze_u) * 0.14 + breeze_d * 0.42) * wake_w

            m.u += (eff_vu * dt) / max(120.0, float(span))
            m.depth += (eff_vd * dt) / max(18.0, max_loft)
            m.spin_phase = (m.spin_phase + (m.spin_speed + breeze_u * 0.012 * wake_w) * dt) % 8.0

            # Seamless wrap along edge & soft elastic air-cushion reflection inward/outward
            if m.u < 0.03:
                m.u += 0.94
            elif m.u > 0.97:
                m.u -= 0.94

            if m.depth < 0.05:
                m.depth = 0.05 + (0.05 - m.depth) * 0.5
                m.vd = abs(m.vd)
            elif m.depth > 0.95:
                m.depth = 0.95 - (m.depth - 0.95) * 0.5
                m.vd = -abs(m.vd)

            # Select stamp & rotation frame
            if m.kind == 0:
                st_idx = int(m.spin_phase) % 8
            elif m.kind == 1:
                # Parachute plume tilts gently with its sway!
                tilt_i = max(0, min(5, int(round(2.5 + math.sin(t_now * 1.65 + m.phase) * 2.2))))
                st_idx = 8 + tilt_i
            elif m.kind == 2:
                st_idx = 14  # Macro lens bokeh orb
            else:
                st_idx = 15  # Twinkling micro-fluff spore

            s_size, s_halo_sub, s_core_sub = stamps[st_idx]

            # Optical Tyndall illumination: catkins drifting through the cursor's sunbeam glow brightly!
            edge_fade = math.sin(max(0.0, min(1.0, m.u)) * math.pi) ** 1.2
            spot_illum = math.exp(-0.5 * ((du_cur / max(0.14, 0.36 - 0.12 * prox)) ** 2))
            twinkle = 0.80 + 0.20 * math.sin(t_now * (2.4 if m.kind != 3 else 4.6) + m.phase)
            depth_fade = 1.0 - 0.32 * (m.depth ** 1.6)
            wake_fade = (
                1.0
                if idx < 12
                else min(1.0, max(0.0, (prox - (idx - 12) / 34.0) * 3.2))
            )

            intensity = (
                m.lum_gain
                * edge_fade
                * depth_fade
                * twinkle
                * wake_fade
                * (0.26 * (1.0 - prox) + (0.30 + 0.92 * spot_illum) * (0.28 + 0.72 * prox))
            )
            if intensity <= 0.015:
                continue

            pos_along = m.u * (span - 1.0)
            pos_d = 2.5 + m.depth * max_loft
            if vertical:
                py = pos_along
                px = ((band - 1.0) - pos_d) if edge == "right" else pos_d
            else:
                px = pos_along
                py = ((band - 1.0) - pos_d) if edge == "bottom" else pos_d

            half_s = (s_size - 1) * 0.5
            tl_x = px - half_s
            tl_y = py - half_s
            ix = int(math.floor(tl_x))
            iy = int(math.floor(tl_y))
            sx_i = min(SUBPIX_STEPS - 1, int((tl_x - ix) * SUBPIX_STEPS))
            sy_i = min(SUBPIX_STEPS - 1, int((tl_y - iy) * SUBPIX_STEPS))

            # Clipped 2D slice stamping (~1.4 microseconds per catkin!)
            x0 = 0 if ix < 0 else ix
            y0 = 0 if iy < 0 else iy
            x1 = w if (ix + s_size) > w else (ix + s_size)
            y1 = h if (iy + s_size) > h else (iy + s_size)
            if x1 <= x0 or y1 <= y0:
                continue

            sx0, sy0 = x0 - ix, y0 - iy
            sx1, sy1 = sx0 + (x1 - x0), sy0 + (y1 - y0)
            halo_buf[y0:y1, x0:x1] += s_halo_sub[sy_i, sx_i, sy0:sy1, sx0:sx1] * intensity
            core_buf[y0:y1, x0:x1] += s_core_sub[sy_i, sx_i, sy0:sy1, sx0:sx1] * (intensity * 1.08)

        # =====================================================================
        # 3. Backlit Sunbeam Color Grading -> Premultiplied BGRA DIB Buffer
        # =====================================================================
        np.clip(halo_buf, 0.0, 1.0, out=halo_buf)
        np.clip(core_buf, 0.0, 1.0, out=core_buf)

        # Warm sunlit tinting: palette aura + champagne-ivory backlit silk core (255, 251, 236)
        r_h = min(255.0, rgb[0] * 0.82 + 46.0)
        g_h = min(255.0, rgb[1] * 0.84 + 42.0)
        b_h = min(255.0, rgb[2] * 0.80 + 36.0)

        # Combined alpha & soft highlight compression (never clips harshly!)
        tot_a = np.clip(halo_buf * 0.78 + core_buf * 0.96, 0.0, 1.0)
        # Premultiplied RGB directly in [0..255]:
        pm_b = np.clip((halo_buf * (b_h * 0.76) + core_buf * 234.0), 0.0, tot_a * 255.0)
        pm_g = np.clip((halo_buf * (g_h * 0.76) + core_buf * 250.0), 0.0, tot_a * 255.0)
        pm_r = np.clip((halo_buf * (r_h * 0.76) + core_buf * 255.0), 0.0, tot_a * 255.0)

        bgra[..., 0] = (pm_b + 0.5).astype(np.uint8)
        bgra[..., 1] = (pm_g + 0.5).astype(np.uint8)
        bgra[..., 2] = (pm_r + 0.5).astype(np.uint8)
        bgra[..., 3] = (tot_a * 255.0 + 0.5).astype(np.uint8)

    def update(
        self,
        mon: Box,
        edge: str,
        length_pct: float,
        thickness: int,
        rgb: tuple[int, int, int],
        alpha_scale: float,
        cursor_pos: tuple[int, int] | None = None,
        proximity: float = 0.0,
    ) -> None:
        now = time.perf_counter()
        dt = 0.016 if self._last_t <= 0.0 else max(0.002, min(0.065, now - self._last_t))
        self._last_t = now

        # Smooth proximity & track real mouse velocity to generate aerodynamic breeze wake!
        p_target = max(0.0, min(1.0, proximity))
        self._smooth_prox += (p_target - self._smooth_prox) * min(1.0, dt * 14.0)
        sp_prox = self._smooth_prox

        vertical = edge in ("left", "right")
        if cursor_pos is not None and self._last_cursor is not None and sp_prox > 0.03:
            vx_c = (cursor_pos[0] - self._last_cursor[0]) / dt
            vy_c = (cursor_pos[1] - self._last_cursor[1]) / dt
            along_v = vy_c if vertical else vx_c
            # Positive inward_v when cursor approaches the bezel (pushes air & catkins!)
            if edge == "right":
                inward_v = vx_c
            elif edge == "left":
                inward_v = -vx_c
            elif edge == "bottom":
                inward_v = vy_c
            else:
                inward_v = -vy_c
            along_v = max(-420.0, min(420.0, along_v))
            inward_v = max(-360.0, min(360.0, inward_v))
            self._breeze_along += (along_v * 0.22 - self._breeze_along) * min(1.0, dt * 9.0)
            self._breeze_inward += (inward_v * 0.18 - self._breeze_inward) * min(1.0, dt * 9.0)
        else:
            decay = math.exp(-5.0 * dt)
            self._breeze_along *= decay
            self._breeze_inward *= decay
        self._last_cursor = cursor_pos

        if sp_prox < 0.06:
            alpha_scale *= 0.84 + 0.16 * math.sin(now * 1.9)

        alpha_u8 = max(0, min(255, int(round(alpha_scale * 255.0))))
        if alpha_u8 <= 3:
            self.hide()
            return

        # Eco throttle when sleeping far away (~20 FPS idle, full 90-165 FPS when approaching!)
        if sp_prox < 0.05 and self._visible and (now - self._last_idle_draw) < 0.048:
            return
        self._last_idle_draw = now

        hwnd = self._ensure_window()
        if not hwnd:
            return

        mon_span = mon.height if vertical else mon.width
        # Generous airy canvas so willow catkins can float freely inward without box clipping!
        span_len = min(
            mon_span - 16,
            max(260, int(round(mon_span * max(0.18, min(1.0, length_pct * 1.32))))),
        )
        band_depth = max(48, min(92, 46 + int(thickness) * 5))
        w, h = (band_depth, span_len) if vertical else (span_len, band_depth)

        if not self._ensure_dib(w, h):
            return

        # Smoothly glide canvas window & internal spotlight toward cursor along the edge
        if vertical:
            center_c = mon.top + mon.height * 0.5
            target_c = center_c
            if cursor_pos is not None and sp_prox > 0.01:
                blend_k = min(1.0, sp_prox * 1.32)
                target_c = center_c + (cursor_pos[1] - center_c) * blend_k
            if self._smooth_pos is None:
                self._smooth_pos = target_c
            else:
                self._smooth_pos += (target_c - self._smooth_pos) * min(1.0, dt * 15.0)
            y = int(round(max(mon.top, min(mon.bottom - h, self._smooth_pos - h * 0.5))))
            x = mon.left if edge == "left" else mon.right - w
            cur_local = ((cursor_pos[1] - y) / max(1.0, float(h))) if cursor_pos is not None else 0.5
        else:
            center_c = mon.left + mon.width * 0.5
            target_c = center_c
            if cursor_pos is not None and sp_prox > 0.01:
                blend_k = min(1.0, sp_prox * 1.32)
                target_c = center_c + (cursor_pos[0] - center_c) * blend_k
            if self._smooth_pos is None:
                self._smooth_pos = target_c
            else:
                self._smooth_pos += (target_c - self._smooth_pos) * min(1.0, dt * 15.0)
            x = int(round(max(mon.left, min(mon.right - w, self._smooth_pos - w * 0.5))))
            y = mon.top if edge == "top" else mon.bottom - h
            cur_local = ((cursor_pos[0] - x) / max(1.0, float(w))) if cursor_pos is not None else 0.5

        cursor_frac = 0.5 + (max(0.10, min(0.90, cur_local)) - 0.5) * min(1.0, sp_prox * 1.4)

        self._render_willow_frame(
            w=w,
            h=h,
            edge=edge,
            rgb=rgb,
            thickness=thickness,
            prox=sp_prox,
            cursor_frac=cursor_frac,
            dt=dt,
            t_now=now,
        )

        if self._bgra_buf is not None and self._bits_ptr:
            ctypes.memmove(self._bits_ptr, self._bgra_buf.ctypes.data, self._bgra_buf.nbytes)

        pt_dst = POINT(x, y)
        sz = SIZE(w, h)
        pt_src = POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, alpha_u8, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(
            hwnd,
            None,
            ctypes.byref(pt_dst),
            ctypes.byref(sz),
            self._mem_dc,
            ctypes.byref(pt_src),
            0,
            ctypes.byref(blend),
            ULW_ALPHA,
        )

        if not self._visible:
            user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            )
            self._visible = True
