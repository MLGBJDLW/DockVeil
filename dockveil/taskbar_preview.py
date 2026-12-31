"""Keep Explorer's own live previews anchored to a reflowed taskbar."""
from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass

from .win32_api import (
    RECT, SWP_NOACTIVATE, SWP_NOSIZE, SWP_NOZORDER, Box, get_class_name,
    get_window_box, is_window_cloaked, user32,
)

GW_OWNER = 4
_MOVE = SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
_ISLAND = "XamlExplorerHostIslandWindow"
_THUMBNAIL = "TaskListThumbnailWnd"


def preview_offset(
    mon: Box, tb: Box, active: Box, edge: str, bridge: tuple[int, int, int, int],
    popup: Box, cursor: tuple[int, int],
) -> tuple[int, int]:
    """Map the bridge-local icon anchor to the monitor, retaining the native gap."""
    vertical = edge in ("left", "right")
    if not active.contains(*cursor) or not popup.intersects(mon):
        return 0, 0
    if popup.width > mon.width or popup.height > mon.height:
        return 0, 0
    if edge == "right":
        gap, cross = tb.left - popup.right, active.left - tb.left
    elif edge == "left":
        gap, cross = popup.left - tb.right, active.right - tb.right
    elif edge == "bottom":
        gap, cross = tb.top - popup.bottom, active.top - tb.top
    else:
        gap, cross = popup.top - tb.bottom, active.bottom - tb.bottom
    thickness = tb.width if vertical else tb.height
    if not -thickness // 2 <= gap <= thickness:
        return 0, 0

    center = (popup.top + popup.bottom) / 2 if vertical else (popup.left + popup.right) / 2
    pointer = cursor[1] if vertical else cursor[0]
    along = bridge[1] if vertical else bridge[0]
    # Some builds already account for the inset. Never add it twice, or
    # drag an unrelated shell flyout to the pointer as it passes another icon.
    error = abs(pointer - center)
    corrected = abs(pointer - center - along)
    span = popup.height if vertical else popup.width
    # During the opening animation the region can include both the previous
    # and the current preview. Its centre is temporarily between the two icons.
    if min(error, corrected) > max(thickness, span / 2):
        return 0, 0
    if error <= corrected:
        along = 0
    if gap == -abs(cross):
        cross = 0

    dx, dy = (cross, along) if vertical else (along, cross)
    return (max(mon.left - popup.left, min(mon.right - popup.right, dx)),
            max(mon.top - popup.top, min(mon.bottom - popup.bottom, dy)))


def _windows_of_class(name: str, thread: int):
    # EnumWindows omits the taskbar's topmost XAML island on current Win11.
    hwnd = None
    while hwnd := user32.FindWindowExW(None, hwnd, name, None):
        if (user32.GetWindowThreadProcessId(hwnd, None) == thread
                and user32.IsWindowVisible(hwnd) and not is_window_cloaked(hwnd)):
            yield int(hwnd)


@dataclass
class _Placement:
    hwnd: int
    thread: int
    name: str
    origin: Box
    moved: Box
    region: Box
    anchor: int

    def owned(self) -> bool:
        return (user32.GetWindowThreadProcessId(self.hwnd, None) == self.thread
                and get_class_name(self.hwnd) == self.name
                and get_window_box(self.hwnd) == self.moved)

    def protects(self, cursor: tuple[int, int]) -> bool:
        return self.region.contains(cursor[0] - self.moved.left,
                                    cursor[1] - self.moved.top, margin=16)


class TaskbarPreview:
    def __init__(self):
        self._placement: _Placement | None = None
        self._outgoing: _Placement | None = None
        self._switch_started: float | None = None

    def reset(self) -> None:
        self._switch_started = None
        self._outgoing = None
        placed, self._placement = self._placement, None
        if placed and placed.owned():
            user32.SetWindowPos(placed.hwnd, None, placed.origin.left, placed.origin.top, 0, 0, _MOVE)

    def sync(self, hwnd: int, mon: Box, tb: Box, active: Box, edge: str,
             bridge: tuple[int, int, int, int] | None, cursor: tuple[int, int]) -> bool:
        """Move only a live preview for this taskbar and preserve its real hit region."""
        if not bridge or active == tb:
            self.reset()
            return False
        if not self._placement and not active.contains(*cursor):
            self._outgoing = None
            return False

        vertical = edge in ("left", "right")
        pointer = cursor[1] if vertical else cursor[0]
        half_button = (tb.width if vertical else tb.height) * .5
        placed = self._placement
        thread = user32.GetWindowThreadProcessId(hwnd, None)
        if (placed and placed.name == _ISLAND and active.contains(*cursor)
                and abs(pointer - placed.anchor) > half_button):
            # Keep the outgoing preview anchored through Explorer's hover
            # delay. Its owned marker normally closes just before the new
            # layout. Bound the wait for builds that retain the marker.
            now = time.perf_counter()
            if self._switch_started is None:
                self._switch_started = now
            if (now - self._switch_started < .24
                    and any(user32.GetWindow(h, GW_OWNER) == hwnd
                            for h in _windows_of_class("Xaml_WindowedPopupClass", thread))):
                return True
            # Explorer measures the next preview relative to the island's
            # current origin. Release the old translation before that layout,
            # otherwise every switch subtracts the capsule inset once more.
            self.reset()
            self._outgoing = placed
        else:
            self._switch_started = None

        # The 0x0 Xaml_WindowedPopupClass appears *after* the opening animation.
        # The actual thumbnail and its hit target share the island's region
        # from the first visible frame. Scope this to the taskbar GUI thread.
        for name in (_ISLAND, _THUMBNAIL):
            for host in _windows_of_class(name, thread):
                box = get_window_box(host)
                if not box:
                    continue
                if name == _ISLAND:
                    rc = RECT()
                    if user32.GetWindowRgnBox(host, ctypes.byref(rc)) != 2:  # SIMPLEREGION
                        continue
                    region = Box(*rc.as_tuple())
                else:
                    region = Box(0, 0, box.width, box.height)
                outgoing = self._outgoing
                if (outgoing and outgoing.hwnd == host and region == outgoing.region
                        and abs(pointer - outgoing.anchor) > half_button):
                    return False
                self._outgoing = None
                # Exclude tooltips, empty hosts and unconstrained desktop islands.
                if min(region.width, region.height) < 64 or (
                    region.width >= mon.width and region.height >= mon.height
                ):
                    continue
                old = self._placement
                if old and old.hwnd == host and old.owned():
                    if region == old.region:
                        return active.contains(*cursor) or old.protects(cursor)
                    if (name == _ISLAND
                            and region.contains(old.region.left, old.region.top)
                            and region.contains(old.region.right, old.region.bottom)
                            and (active.contains(*cursor) or old.protects(cursor))):
                        # Don't shift back while the outgoing thumbnail is
                        # still included in the transition region.
                        return True
                    # A new app in the same XAML host resets the local region.
                    # Always compute from the original host, never the last shift.
                    origin = old.origin
                else:
                    origin = box
                popup = Box(origin.left + region.left, origin.top + region.top,
                            origin.left + region.right, origin.top + region.bottom)
                dx, dy = preview_offset(mon, tb, active, edge, bridge, popup, cursor)
                if not (dx or dy):
                    continue
                if old and old.hwnd != host:
                    self.reset()
                dest = Box(origin.left + dx, origin.top + dy, origin.right + dx, origin.bottom + dy)
                if box != dest and not user32.SetWindowPos(host, None, dest.left, dest.top, 0, 0, _MOVE):
                    continue
                center = ((popup.top + popup.bottom) // 2 + dy if vertical
                          else (popup.left + popup.right) // 2 + dx)
                anchor = center if abs(center - pointer) <= half_button else pointer
                self._placement = _Placement(host, thread, name, origin, dest, region, anchor)
                return True
        self.reset()
        return False
