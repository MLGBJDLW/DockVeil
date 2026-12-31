"""Worker-owned GDI capture surfaces. Only immutable snapshots leave this thread."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass

import numpy as np

from .edge_glow import BITMAPINFO, BITMAPINFOHEADER, DIB_RGB_COLORS
from .win32_api import (
    Box, PW_RENDERFULLCONTENT, SRCCOPY, gdi32, get_window_box, is_window_hung, user32,
)


@dataclass(frozen=True)
class GlassLayout:
    hwnd: int
    bridge: int
    bar: Box
    monitor: Box
    capsule: Box
    bridge_rect: tuple[int, int, int, int]
    edge: str
    radius: int
    rounded: bool
    refraction: float
    frost: float

    @property
    def vertical(self) -> bool:
        return self.edge in ("left", "right")

    @property
    def background(self) -> Box:
        margin = 24 + (10 if self.rounded else 0)
        c, m = self.capsule, self.monitor
        return Box(max(m.left, c.left - margin), max(m.top, c.top - margin),
                   min(m.right, c.right + margin), min(m.bottom, c.bottom + margin))

    @property
    def icon_bounds(self) -> tuple[int, int, int, int]:
        x, y, w, h = self.bridge_rect
        c = self.capsule
        x += self.bar.left - c.left
        y += self.bar.top - c.top
        return (max(0, x), max(0, y), min(c.width, x+w) - max(0, x),
                min(c.height, y+h) - max(0, y))

    def current(self) -> bool:
        if get_window_box(self.hwnd) != self.bar or user32.GetParent(self.bridge) != self.hwnd:
            return False
        x, y, w, h = self.bridge_rect
        x += self.bar.left
        y += self.bar.top
        return get_window_box(self.bridge) == Box(x, y, x+w, y+h)


class _CaptureDib:
    def __init__(self):
        self.dc = self.bitmap = self.old = 0
        self.pixels: np.ndarray | None = None

    def close(self):
        self.pixels = None
        if self.dc:
            if self.old:
                gdi32.SelectObject(self.dc, self.old)
            if self.bitmap:
                gdi32.DeleteObject(self.bitmap)
            gdi32.DeleteDC(self.dc)
            self.dc = self.bitmap = self.old = 0

    def ensure(self, screen: int, box: Box) -> bool:
        w, h = box.width, box.height
        if self.pixels is not None and self.pixels.shape == (h, w, 4):
            return True
        self.close()
        if w <= 0 or h <= 0:
            return False
        self.dc = gdi32.CreateCompatibleDC(screen)
        if not self.dc:
            return False
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = w
        info.bmiHeader.biHeight = -h
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        bits = ctypes.c_void_p()
        self.bitmap = gdi32.CreateDIBSection(
            self.dc, ctypes.byref(info), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
        )
        if self.bitmap and bits.value:
            self.old = gdi32.SelectObject(self.dc, self.bitmap)
            if self.old:
                buf = (ctypes.c_uint8 * (w*h*4)).from_address(bits.value)
                self.pixels = np.ctypeslib.as_array(buf).reshape(h, w, 4)
                return True
        self.close()
        return False


class CaptureSurfaces:
    def __init__(self):
        self.taskbar = _CaptureDib()
        self.desktop = _CaptureDib()

    def close(self):
        self.taskbar.close()
        self.desktop.close()

    def read(self, layout: GlassLayout, icons: bool, desktop: bool) -> bool:
        if not layout.current() or (icons and is_window_hung(layout.hwnd)):
            return False
        screen = user32.GetDC(None)
        if not screen:
            return False
        try:
            if icons:
                if not self.taskbar.ensure(screen, layout.bar):
                    return False
                # A successful PrintWindow may leave an unpainted DIB on login.
                self.taskbar.pixels.fill(0)
                if not user32.PrintWindow(layout.hwnd, self.taskbar.dc, PW_RENDERFULLCONTENT):
                    return False
            if desktop:
                area = layout.background
                if not self.desktop.ensure(screen, area) or not gdi32.BitBlt(
                    self.desktop.dc, 0, 0, area.width, area.height, screen, area.left, area.top, SRCCOPY
                ):
                    return False
            return bool(gdi32.GdiFlush()) and layout.current()
        finally:
            user32.ReleaseDC(None, screen)
