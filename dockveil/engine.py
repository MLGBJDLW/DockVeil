from __future__ import annotations

import ctypes
import math
import threading
import time
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass, field

from .config import DockVeilConfig
from .edge_glow import EdgeGlowOverlay
from .taskbar_preview import TaskbarPreview
from .taskbar_veil import TaskbarGlassVeil
from .win32_api import (
    Box,
    GWL_EXSTYLE,
    GWL_STYLE,
    HWND_TOPMOST,
    HighResSleeper,
    LWA_ALPHA,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MONITOR_DEFAULTTONEAREST,
    MSG,
    MonitorData,
    QUNS_BUSY,
    QUNS_PRESENTATION_MODE,
    QUNS_RUNNING_D3D_FULL_SCREEN,
    SW_SHOW,
    SW_SHOWNOACTIVATE,
    SWP_ASYNCWINDOWPOS,
    SWP_FRAMECHANGED,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
    SWP_NOZORDER,
    VK_LBUTTON,
    VK_LWIN,
    VK_RWIN,
    WS_CAPTION,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TRANSPARENT,
    WS_THICKFRAME,
    apply_taskbar_material,
    clear_window_layered,
    clear_window_region,
    enum_monitors,
    enum_windows,
    get_class_name,
    get_cursor_pos,
    get_extended_frame_box,
    get_monitor_work_area,
    get_primary_work_area,
    get_process_exe_name,
    get_window_box,
    is_window_cloaked,
    is_window_hung,
    key_pressed,
    key_was_pressed,
    query_user_notification_state,
    set_window_rect_region,
    set_work_area,
    user32,
)

WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001
HOTKEY_ID = 0x4456  # 'DV'
BRIDGE_CLASS = "Windows.UI.Composition.DesktopWindowContentBridge"

SHELL_POPUP_PROCESSES = {
    "startmenuexperiencehost.exe",
    "searchhost.exe",
    "searchapp.exe",
    "shellexperiencehost.exe",
    "shellhost.exe",
    "widgets.exe",
    "textinputhost.exe",
}

SHELL_POPUP_CLASSES = {
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland",
    "TaskListThumbnailWnd",
    "TaskListOverlayWnd",
    "XamlExplorerHostIslandWindow",
    "Windows.UI.Core.CoreWindow",
    "#32768",
}

FLOAT_POPUP_CLASSES = (
    "NotifyIconOverflowWindow",
    "TopLevelWindowForOverflowXamlIsland",
    "TaskListThumbnailWnd",
    "#32768",
)

IGNORE_WINDOW_CLASSES = {
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "Progman",
    "WorkerW",
    "Windows.UI.Core.CoreWindow",
    "EdgeUiInputTopWndClass",
    "TaskListThumbnailWnd",
}

EDGE_LABELS_ZH = {
    "left": "左侧",
    "top": "顶部",
    "right": "右侧",
    "bottom": "底部",
}


user32.PeekMessageW.argtypes = [
    ctypes.POINTER(MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
    wintypes.UINT,
]
user32.PeekMessageW.restype = wintypes.BOOL

user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
user32.TranslateMessage.restype = wintypes.BOOL

user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
user32.DispatchMessageW.restype = ctypes.c_ssize_t

user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL

user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL


def detect_edge(mon: Box, tb: Box) -> str:
    if tb.width < tb.height:
        return "left" if abs(tb.left - mon.left) <= abs(mon.right - tb.right) else "right"
    return "top" if abs(tb.top - mon.top) <= abs(mon.bottom - tb.bottom) else "bottom"


def compute_docked_work_area(mon: Box, tb: Box, edge: str) -> Box:
    if edge == "left":
        return Box(tb.right, mon.top, mon.right, mon.bottom)
    if edge == "right":
        return Box(mon.left, mon.top, tb.left, mon.bottom)
    if edge == "top":
        return Box(mon.left, tb.bottom, mon.right, mon.bottom)
    return Box(mon.left, mon.top, mon.right, tb.top)


def apply_easing(t: float, kind: str) -> float:
    if t <= 0.0:
        return 0.0
    if t >= 1.0:
        return 1.0
    if kind == "linear":
        return t
    if kind == "cubic_out":
        u = 1.0 - t
        return 1.0 - u * u * u
    if kind == "expo_out":
        return 1.0 - (2.0 ** (-10.0 * t))
    if kind == "spring":
        # Critically damped spring, normalized to the selected duration. A
        # clamped overshooting spring used to terminate at t = pi / 15.
        x = 7.5 * t
        return (1.0 - (1.0 + x) * math.exp(-x)) / (1.0 - 8.5 * math.exp(-7.5))
    u = 1.0 - t
    return 1.0 - u * u * u


def _smooth_opacity(level: float, target: float, dt: float) -> float:
    if abs(target - level) <= 0.005:
        return target
    return target + (level - target) * math.exp(-18.0 * dt)


def compute_edge_distance(cursor: tuple[int, int], mon: Box, edge: str) -> int:
    cx, cy = cursor
    if not mon.contains(cx, cy, margin=2):
        return 9999
    if edge == "left":
        return max(0, cx - mon.left)
    if edge == "right":
        return max(0, mon.right - 1 - cx)
    if edge == "top":
        return max(0, cy - mon.top)
    return max(0, mon.bottom - 1 - cy)


def _boxes_close(a: Box, b: Box, tol: int = 8) -> bool:
    return (
        abs(a.left - b.left) <= tol
        and abs(a.top - b.top) <= tol
        and abs(a.right - b.right) <= tol
        and abs(a.bottom - b.bottom) <= tol
    )


def _fit_zoomed_window(hwnd: int, target: Box) -> bool:
    """Resize an already-maximized (IsZoomed) window cleanly to target work-area without flash."""
    box = get_window_box(hwnd)
    ext = get_extended_frame_box(hwnd)
    if not box or not ext:
        return False
    if (
        abs(ext.left - target.left) <= 1
        and abs(ext.top - target.top) <= 1
        and abs(ext.right - target.right) <= 1
        and abs(ext.bottom - target.bottom) <= 1
    ):
        return False
    pad_l = max(0, ext.left - box.left)
    pad_t = max(0, ext.top - box.top)
    pad_r = max(0, box.right - ext.right)
    pad_b = max(0, box.bottom - ext.bottom)
    tx = target.left - pad_l
    ty = target.top - pad_t
    tw = target.width + pad_l + pad_r
    th = target.height + pad_t + pad_b
    return bool(
        user32.SetWindowPos(
            hwnd,
            None,
            tx,
            ty,
            tw,
            th,
            SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_ASYNCWINDOWPOS,
        )
    )


@dataclass
class TaskbarTrack:
    hwnd: int
    is_primary: bool
    hmonitor: int
    mon_full: Box
    tb_box: Box
    edge: str
    active_box: Box = field(default_factory=lambda: Box(0, 0, 1920, 48))
    docked_work: Box = field(default_factory=lambda: Box(0, 0, 1920, 1080))
    progress: float = 1.0
    anim_start_progress: float = 1.0
    anim_target: float = 1.0
    anim_start_time: float = 0.0
    reason: str = "初始化"
    hover_enter_time: float | None = None
    leave_time: float | None = None
    force_reveal_until: float = 0.0
    is_shown_win32: bool = True
    is_cloaked_hidden: bool = False
    is_layered_win32: bool = False
    is_clickthrough_win32: bool = False
    work_area_yielded: bool = False
    applied_work_area: Box | None = None
    yielded_snapped: dict[int, tuple[Box, Box]] = field(default_factory=dict)
    cursor_proximity: float = 0.0
    has_blocking_window: bool = False
    is_fullscreen: bool = False
    last_material_apply: float = 0.0
    last_alpha: int = -1
    last_rgn_key: tuple | None = None
    bridge_hwnd: int = 0
    dpi: int = 0
    layout_ready_at: float = 0.0
    bridge_ready_at: float = 0.0
    last_bridge_rect: tuple[int, int, int, int] | None = None
    icon_hover_smooth: float = 1.0
    preview: TaskbarPreview = field(default_factory=TaskbarPreview)
    glow: EdgeGlowOverlay = field(default_factory=EdgeGlowOverlay)
    veil: TaskbarGlassVeil = field(default_factory=TaskbarGlassVeil)


@dataclass(frozen=True)
class TaskbarSnapshot:
    hwnd: int
    is_primary: bool
    mon_full: Box
    tb_box: Box
    edge: str
    progress: float
    target: float
    reason: str
    cursor_proximity: float
    has_blocking_window: bool
    is_fullscreen: bool
    is_visible: bool


@dataclass(frozen=True)
class EngineSnapshot:
    running: bool = False
    enabled: bool = True
    manual_pinned: bool = False
    work_area_expanded: bool = False
    primary_work_area: Box = field(default_factory=lambda: Box(0, 0, 1920, 1080))
    cursor_pos: tuple[int, int] = (0, 0)
    shell_popup_active: bool = False
    hotkey_registered: bool = False
    taskbars: tuple[TaskbarSnapshot, ...] = ()
    activity_history: tuple[float, ...] = ()
    logs: tuple[str, ...] = ()


class TaskbarEngine:
    """
    Ultra-low-CPU, high-refresh-rate (up to 240Hz) zero-injection Win32 taskbar controller.
    Uses HighResSleeper during animations, O(1) popup detection, GDI-cached Edge Glow,
    and lock-free atomic snapshot publishing for the GUI.
    """

    def __init__(self, config: DockVeilConfig) -> None:
        self._lock = threading.RLock()
        self.config = config
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._target_anim_hz: int = 165

        self._tracks: dict[int, TaskbarTrack] = {}
        self._monitors: list[MonitorData] = []
        self._manual_pinned: bool = False
        self._work_area_expanded: bool = False
        self._primary_docked_work: Box | None = None
        self._cached_work_area: Box = Box(0, 0, 1920, 1080)
        self._shell_popup_active: bool = False
        self._hotkey_registered: bool = False
        self._hotkey_spec: tuple[bool, bool, bool, bool, int] | None = None
        self._theme_accent_rgb: tuple[int, int, int] = (246, 206, 94)
        self._own_gui_hwnd: int = 0

        # Timers & caches to avoid redundant Win32 syscalls
        self._last_scan_time: float = 0.0
        self._last_tick_time: float = 0.0
        self._last_cursor: tuple[int, int] | None = None
        self._motion_until = 0.0
        self._last_popup_check_time: float = 0.0
        self._last_window_check_time: float = 0.0
        self._last_workarea_check_time: float = 0.0
        self._last_snap_publish_time: float = 0.0
        self._last_material_sig: tuple | None = None
        self._last_fg_hwnd: int = -1
        self._last_fg_is_popup: bool = False

        self._history: deque[float] = deque([1.0] * 90, maxlen=90)
        self._last_history_time: float = 0.0
        self._logs: deque[str] = deque(maxlen=40)
        self._published_snapshot: EngineSnapshot = EngineSnapshot()

    def set_display_refresh_rate(self, hz: int) -> None:
        self._target_anim_hz = max(60, min(240, int(hz)))

    def set_own_gui_hwnd(self, hwnd: int) -> None:
        with self._lock:
            self._own_gui_hwnd = int(hwnd)

    def set_theme_accent_rgb(self, rgb: tuple[int, int, int]) -> None:
        if rgb != self._theme_accent_rgb:
            with self._lock:
                self._theme_accent_rgb = rgb

    def log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        with self._lock:
            self._logs.appendleft(f"[{ts}] {msg}")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="DockVeilEngine", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
        self._thread = None

    def toggle_enabled(self) -> bool:
        with self._lock:
            self.config.enabled = not self.config.enabled
            state = self.config.enabled
        self.log("自动隐藏引擎已开启" if state else "自动隐藏引擎已暂停")
        return state

    def toggle_manual_pin(self) -> bool:
        with self._lock:
            self._manual_pinned = not self._manual_pinned
            pinned = self._manual_pinned
        self.log("已固定展开任务栏" if pinned else "已恢复自动隐藏托管")
        return pinned

    def pulse_reveal(self, duration_s: float = 2.0) -> None:
        now = time.perf_counter()
        with self._lock:
            for tr in self._tracks.values():
                tr.force_reveal_until = max(tr.force_reveal_until, now + duration_s)
        self.log(f"临时唤出任务栏 ({duration_s:.1f}s)")

    def force_rescan(self) -> None:
        with self._lock:
            self._last_scan_time = 0.0
            self._last_workarea_check_time = 0.0
            self._last_material_sig = None

    def emergency_restore(self) -> None:
        with self._lock:
            self.config.enabled = False
            self.config.material_mode = "native"
            self.config.floating_rounded = False
            self.config.icon_idle_dim = False
            self.config.taskbar_opacity = 1.0
            self._manual_pinned = False
        self._restore_all_win32(reset_material=True)
        self.log("已执行安全恢复：任务栏与桌面工作区已还原")

    def reflow_maximized_windows(self) -> int:
        with self._lock:
            tracks = list(self._tracks.values())
            enabled = self.config.enabled
            expand_wa = self.config.expand_work_area
            reveal_mode = self.config.reveal_mode
            own_hwnd = self._own_gui_hwnd

        if tracks:
            total = 0
            for tr in tracks:
                want_exp = (
                    enabled
                    and expand_wa
                    and not (reveal_mode == "dodge" and tr.work_area_yielded)
                )
                want_box = tr.mon_full if want_exp else tr.docked_work
                set_work_area(want_box, broadcast=False)
                tr.applied_work_area = want_box
                total += self._reflow_monitor_windows(tr, expand=want_exp)
            self.log(f"已重新适配 {total} 个窗口")
            return total

        monitors = enum_monitors()
        primary = next((m for m in monitors if m.is_primary), monitors[0] if monitors else None)
        if not primary:
            return 0
        target_box = primary.work
        count = 0

        def _pred(h: int) -> bool:
            if h == own_hwnd or not user32.IsWindowVisible(h) or user32.IsIconic(h):
                return False
            if not user32.IsZoomed(h) or is_window_cloaked(h) or is_window_hung(h):
                return False
            cls = get_class_name(h)
            if cls in IGNORE_WINDOW_CLASSES:
                return False
            if int(user32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST) or 0) != primary.hmonitor:
                return False
            return True

        for h in enum_windows(_pred):
            if _fit_zoomed_window(h, target_box):
                count += 1
        self.log(f"已重新适配 {count} 个最大化窗口")
        return count

    def get_snapshot(self) -> EngineSnapshot:
        """Lock-free O(1) atomic snapshot read for 240Hz GUI rendering."""
        return self._published_snapshot

    def _publish_snapshot(self, cursor: tuple[int, int]) -> None:
        tracks = sorted(self._tracks.values(), key=lambda t: not t.is_primary)
        tb_snaps = tuple(
            TaskbarSnapshot(
                hwnd=tr.hwnd,
                is_primary=tr.is_primary,
                mon_full=tr.mon_full,
                tb_box=tr.tb_box,
                edge=tr.edge,
                progress=tr.progress,
                target=tr.anim_target,
                reason=tr.reason,
                cursor_proximity=tr.cursor_proximity,
                has_blocking_window=tr.has_blocking_window,
                is_fullscreen=tr.is_fullscreen,
                is_visible=tr.is_shown_win32,
            )
            for tr in tracks
        )
        self._published_snapshot = EngineSnapshot(
            running=True,
            enabled=self.config.enabled,
            manual_pinned=self._manual_pinned,
            work_area_expanded=self._work_area_expanded,
            primary_work_area=self._cached_work_area,
            cursor_pos=cursor,
            shell_popup_active=self._shell_popup_active,
            hotkey_registered=self._hotkey_registered,
            taskbars=tb_snaps,
            activity_history=tuple(self._history),
            logs=tuple(self._logs),
        )

    # --- Internal High-Precision Thread Loop ---
    def _run_loop(self) -> None:
        self.log("DockVeil 高刷引擎已启动")
        sleeper = HighResSleeper()
        msg = MSG()
        try:
            self._cached_work_area = get_primary_work_area()
            self._scan_taskbars()
            self._publish_snapshot(get_cursor_pos())

            while not self._stop_event.is_set():
                t0 = time.perf_counter()
                self._pump_messages(msg)
                self._sync_hotkey()
                try:
                    animating, near_edge = self._tick(t0)
                except Exception as exc:
                    self.log(f"引擎帧异常已自动恢复: {type(exc).__name__}")
                    animating, near_edge = False, False

                moving = t0 < self._motion_until
                if animating or (near_edge and moving):
                    # Native high-refresh animation (up to 240Hz -> 4.16ms step)
                    dt_target = 1.0 / self._target_anim_hz
                    elapsed = time.perf_counter() - t0
                    rem = dt_target - elapsed
                    if rem > 0.0003:
                        sleeper.sleep(rem)
                elif near_edge or moving:
                    # Keep tracking a rapid approach even outside the edge strip.
                    elapsed = time.perf_counter() - t0
                    sleeper.sleep(0.011 - elapsed)
                else:
                    # Keep the idle paint/poll cadence, but wake sooner on the
                    # first movement toward the taskbar after a long pause.
                    for _ in range(3):
                        if self._stop_event.wait(.015) or get_cursor_pos() != self._last_cursor:
                            break
        finally:
            sleeper.close()
            self._unregister_hotkey()
            self._restore_all_win32(reset_material=True)

    def _pump_messages(self, msg: MSG) -> None:
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.toggle_manual_pin()
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _sync_hotkey(self) -> None:
        cfg = self.config
        spec = (
            cfg.hotkey_enabled,
            cfg.hotkey_ctrl,
            cfg.hotkey_alt,
            cfg.hotkey_shift,
            cfg.hotkey_vk,
        )
        if spec == self._hotkey_spec:
            return
        self._unregister_hotkey()
        self._hotkey_spec = spec
        enabled, use_ctrl, use_alt, use_shift, vk = spec
        if not enabled or vk <= 0:
            return
        mods = MOD_NOREPEAT
        if use_ctrl:
            mods |= MOD_CONTROL
        if use_alt:
            mods |= MOD_ALT
        if use_shift:
            mods |= MOD_SHIFT
        ok = bool(user32.RegisterHotKey(None, HOTKEY_ID, mods, vk))
        self._hotkey_registered = ok
        self.log("全局快捷键已注册" if ok else "全局快捷键注册冲突，请更换组合键")

    def _unregister_hotkey(self) -> None:
        if self._hotkey_registered:
            try:
                user32.UnregisterHotKey(None, HOTKEY_ID)
            except Exception:
                pass
            self._hotkey_registered = False

    def _scan_taskbars(self) -> None:
        now = time.perf_counter()
        monitors = enum_monitors()
        mon_map = {m.hmonitor: m for m in monitors}
        found_hwnds: list[tuple[int, bool]] = []

        raw_main = user32.FindWindowW("Shell_TrayWnd", None)
        if raw_main:
            found_hwnds.append((int(raw_main), True))

        # Only enumerate top-level windows for secondary taskbars if multi-monitor!
        if len(monitors) > 1:
            def _pred(h: int) -> bool:
                if get_class_name(h) == "Shell_SecondaryTrayWnd":
                    found_hwnds.append((h, False))
                return False
            enum_windows(_pred)

        active_set = {h for h, _ in found_hwnds}

        with self._lock:
            self._monitors = monitors
            for stale_h in list(self._tracks.keys()):
                if stale_h not in active_set or not user32.IsWindow(stale_h):
                    self._tracks[stale_h].preview.reset()
                    self._tracks[stale_h].glow.destroy()
                    self._tracks[stale_h].veil.destroy()
                    del self._tracks[stale_h]

            for h, is_primary in found_hwnds:
                tb_box = get_window_box(h)
                hmon = int(user32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST) or 0)
                mon = mon_map.get(hmon)
                existing = self._tracks.get(h)
                # Explorer can expose a placeholder HWND, an off-screen box or
                # a square during login, DPI changes and monitor hot-plugging.
                if (not mon or not tb_box or min(tb_box.width, tb_box.height) < 16
                        or not mon.full.intersects(tb_box)
                        or max(tb_box.width, tb_box.height) < 2 * min(tb_box.width, tb_box.height)):
                    if existing:
                        existing.preview.reset()
                        existing.veil.invalidate_capture()
                        existing.veil.hide()
                        existing.glow.hide()
                        existing.layout_ready_at = math.inf
                    continue
                edge = detect_edge(mon.full, tb_box)
                docked_work = compute_docked_work_area(mon.full, tb_box, edge)
                if is_primary:
                    self._primary_docked_work = docked_work

                raw_bridge = user32.FindWindowExW(h, None, BRIDGE_CLASS, None)
                bridge_h = int(raw_bridge) if raw_bridge else 0
                dpi = user32.GetDpiForWindow(h)
                ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
                if existing is None:
                    is_vis = bool(user32.IsWindowVisible(h))
                    init_p = 1.0 if (is_vis or not self.config.enabled) else 0.0
                    tr = TaskbarTrack(
                        hwnd=h,
                        is_primary=is_primary,
                        hmonitor=mon.hmonitor,
                        mon_full=mon.full,
                        tb_box=tb_box,
                        edge=edge,
                        active_box=tb_box,
                        docked_work=docked_work,
                        progress=init_p,
                        anim_start_progress=init_p,
                        anim_target=init_p,
                        bridge_hwnd=bridge_h,
                        dpi=dpi,
                        layout_ready_at=now + 0.08,
                        is_shown_win32=is_vis,
                        is_layered_win32=bool(ex & WS_EX_LAYERED),
                        is_clickthrough_win32=bool(ex & WS_EX_TRANSPARENT),
                    )
                    self._tracks[h] = tr
                    self.log(
                        f"发现{'主' if is_primary else '副'}屏任务栏 · 停靠{EDGE_LABELS_ZH.get(edge, edge)} ({tb_box.width}x{tb_box.height})"
                    )
                else:
                    if (
                        existing.edge != edge
                        or existing.tb_box != tb_box
                        or existing.mon_full != mon.full
                        or existing.hmonitor != mon.hmonitor
                        or existing.dpi != dpi
                        or existing.bridge_hwnd != bridge_h
                        or existing.layout_ready_at == math.inf
                    ):
                        if existing.edge != edge:
                            self.log(f"检测到任务栏切换至{EDGE_LABELS_ZH.get(edge, edge)}停靠")
                        existing.last_rgn_key = None
                        existing.last_bridge_rect = None
                        existing.layout_ready_at = now + 0.08
                        existing.last_alpha = -1
                        existing.preview.reset()
                        existing.veil.invalidate_capture()
                        existing.veil.hide()
                        existing.glow.hide()
                        existing.is_layered_win32 = bool(ex & WS_EX_LAYERED)
                        existing.is_clickthrough_win32 = bool(ex & WS_EX_TRANSPARENT)
                        existing.is_cloaked_hidden = False
                        existing.applied_work_area = None
                    elif (existing.is_layered_win32 != bool(ex & WS_EX_LAYERED)
                          or existing.is_clickthrough_win32 != bool(ex & WS_EX_TRANSPARENT)):
                        # Explorer may recreate only the layered surface at login.
                        existing.is_layered_win32 = bool(ex & WS_EX_LAYERED)
                        existing.is_clickthrough_win32 = bool(ex & WS_EX_TRANSPARENT)
                        existing.last_alpha = -1
                        existing.last_rgn_key = None
                        existing.is_cloaked_hidden = False
                    existing.hmonitor = mon.hmonitor
                    existing.mon_full = mon.full
                    existing.tb_box = tb_box
                    existing.edge = edge
                    existing.docked_work = docked_work
                    existing.dpi = dpi
                    existing.bridge_hwnd = bridge_h

    def _is_shell_popup_open_fast(self) -> bool:
        """O(1) popup detector (~0.05ms, 0 EnumWindows!)."""
        fg = int(user32.GetForegroundWindow() or 0)
        if fg != self._last_fg_hwnd:
            self._last_fg_hwnd = fg
            is_pop = False
            if fg:
                cls = get_class_name(fg)
                if cls in SHELL_POPUP_CLASSES:
                    is_pop = True
                elif get_process_exe_name(fg) in SHELL_POPUP_PROCESSES:
                    is_pop = True
            self._last_fg_is_popup = is_pop

        if self._last_fg_is_popup:
            return True

        # Fast O(1) kernel class lookup for non-focused tray popups / context menus
        for cls_name in FLOAT_POPUP_CLASSES:
            raw_hw = user32.FindWindowW(cls_name, None)
            if raw_hw and user32.IsWindowVisible(raw_hw):
                hw = int(raw_hw)
                box = get_window_box(hw)
                if box and box.width > 10 and box.height > 10 and not is_window_cloaked(hw):
                    return True
        return False

    def _detect_window_states(
        self, tracks: list[TaskbarTrack], check_max: bool, check_overlap: bool, check_fs: bool
    ) -> None:
        for tr in tracks:
            tr.has_blocking_window = bool(check_overlap) and any(
                user32.IsWindow(sh) and user32.IsWindowVisible(sh) and not user32.IsIconic(sh)
                for sh in tr.yielded_snapped
            )
            tr.is_fullscreen = False

        fg = int(user32.GetForegroundWindow() or 0)
        if check_fs and fg and fg != self._own_gui_hwnd:
            fg_cls = get_class_name(fg)
            if fg_cls not in IGNORE_WINDOW_CLASSES and not is_window_cloaked(fg):
                fg_box = get_window_box(fg)
                if fg_box:
                    fg_mon = int(user32.MonitorFromWindow(fg, MONITOR_DEFAULTTONEAREST) or 0)
                    style = user32.GetWindowLongW(fg, GWL_STYLE)
                    borderless_full = not (style & WS_CAPTION)
                    quns = -1
                    for tr in tracks:
                        if tr.hmonitor == fg_mon:
                            covers_mon = (
                                fg_box.left <= tr.mon_full.left
                                and fg_box.top <= tr.mon_full.top
                                and fg_box.right >= tr.mon_full.right
                                and fg_box.bottom >= tr.mon_full.bottom
                            )
                            if covers_mon:
                                if quns < 0:
                                    quns = query_user_notification_state()
                                if borderless_full or quns in (
                                    QUNS_RUNNING_D3D_FULL_SCREEN,
                                    QUNS_BUSY,
                                    QUNS_PRESENTATION_MODE,
                                ):
                                    tr.is_fullscreen = True

        if not (check_max or check_overlap):
            return

        by_mon: dict[int, list[TaskbarTrack]] = {}
        for tr in tracks:
            by_mon.setdefault(tr.hmonitor, []).append(tr)

        def _inspect(h: int) -> bool:
            if not user32.IsWindowVisible(h) or user32.IsIconic(h):
                return False
            ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
            if ex & WS_EX_TOOLWINDOW:
                return False
            cls = get_class_name(h)
            if cls in IGNORE_WINDOW_CLASSES or is_window_cloaked(h):
                return False
            hmon = int(user32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST))
            mon_tracks = by_mon.get(hmon)
            if not mon_tracks:
                return False
            is_zoomed = bool(user32.IsZoomed(h))
            if check_max and is_zoomed:
                for tr in mon_tracks:
                    tr.has_blocking_window = True
                return False
            if check_overlap:
                if is_zoomed:
                    for tr in mon_tracks:
                        if tr.work_area_yielded:
                            tr.has_blocking_window = True
                wbox = get_extended_frame_box(h)
                if wbox and wbox.width > 40 and wbox.height > 40:
                    for tr in mon_tracks:
                        if wbox.intersects(tr.tb_box):
                            tr.has_blocking_window = True
            return False

        enum_windows(_inspect)

    def _reflow_monitor_windows(self, tr: TaskbarTrack, expand: bool) -> int:
        """
        Deterministically fit maximized (IsZoomed) and full-edge Aero-Snapped windows on
        `tr.hmonitor` to either `tr.mon_full` (`expand=True`) or `tr.docked_work` (`expand=False`).
        """
        target = tr.mon_full if expand else tr.docked_work
        own_hwnd = self._own_gui_hwnd
        skip_hwnds = {
            own_hwnd,
            tr.hwnd,
            tr.glow.hwnd,
            tr.veil._underlay.hwnd,
            tr.veil._overlay.hwnd,
        }
        fg = int(user32.GetForegroundWindow() or 0)
        fs_fg = fg if tr.is_fullscreen else 0
        count = 0

        if expand and tr.yielded_snapped:
            for sh, (orig_box, yielded_box) in list(tr.yielded_snapped.items()):
                if (
                    user32.IsWindow(sh)
                    and user32.IsWindowVisible(sh)
                    and not user32.IsIconic(sh)
                    and not user32.IsZoomed(sh)
                    and not is_window_hung(sh)
                ):
                    cur_b = get_window_box(sh)
                    if cur_b and _boxes_close(cur_b, yielded_box, tol=10):
                        if user32.SetWindowPos(
                            sh,
                            None,
                            orig_box.left,
                            orig_box.top,
                            orig_box.width,
                            orig_box.height,
                            SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
                        ):
                            count += 1
            tr.yielded_snapped.clear()

        mon = tr.mon_full
        docked = tr.docked_work
        edge = tr.edge

        def _visit(h: int) -> bool:
            nonlocal count
            if h in skip_hwnds or h == fs_fg:
                return False
            if not user32.IsWindowVisible(h) or user32.IsIconic(h):
                return False
            ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
            if ex & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT):
                return False
            cls = get_class_name(h)
            if cls in IGNORE_WINDOW_CLASSES or cls in SHELL_POPUP_CLASSES:
                return False
            if is_window_cloaked(h) or is_window_hung(h):
                return False
            if int(user32.MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST) or 0) != tr.hmonitor:
                return False

            if user32.IsZoomed(h):
                if _fit_zoomed_window(h, target):
                    count += 1
                return False

            if not expand and h not in tr.yielded_snapped:
                st = user32.GetWindowLongW(h, GWL_STYLE)
                if not ((st & WS_CAPTION) and (st & WS_THICKFRAME)):
                    return False
                box = get_window_box(h)
                ext = get_extended_frame_box(h)
                if not box or not ext or ext.width < 160 or ext.height < 160:
                    return False
                full_v = abs(ext.top - mon.top) <= 4 and abs(ext.bottom - mon.bottom) <= 4
                full_h = abs(ext.left - mon.left) <= 4 and abs(ext.right - mon.right) <= 4
                if not (full_v or full_h):
                    return False

                nx, ny, nw, nh = box.left, box.top, box.width, box.height
                need_snap_yield = False
                if edge == "right" and ext.right > docked.right + 1 and abs(ext.right - mon.right) <= 6:
                    delta = ext.right - docked.right
                    if nw - delta >= 160:
                        nw -= delta
                        need_snap_yield = True
                elif edge == "left" and ext.left < docked.left - 1 and abs(ext.left - mon.left) <= 6:
                    delta = docked.left - ext.left
                    if nw - delta >= 160:
                        nx += delta
                        nw -= delta
                        need_snap_yield = True
                elif edge == "bottom" and ext.bottom > docked.bottom + 1 and abs(ext.bottom - mon.bottom) <= 6:
                    delta = ext.bottom - docked.bottom
                    if nh - delta >= 140:
                        nh -= delta
                        need_snap_yield = True
                elif edge == "top" and ext.top < docked.top - 1 and abs(ext.top - mon.top) <= 6:
                    delta = docked.top - ext.top
                    if nh - delta >= 140:
                        ny += delta
                        nh -= delta
                        need_snap_yield = True

                if need_snap_yield:
                    yielded_box = Box(nx, ny, nx + nw, ny + nh)
                    tr.yielded_snapped[h] = (box, yielded_box)
                    if user32.SetWindowPos(
                        h,
                        None,
                        nx,
                        ny,
                        nw,
                        nh,
                        SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS,
                    ):
                        count += 1
            return False

        enum_windows(_visit)
        return count

    def _sync_monitor_work_areas(
        self,
        tracks: list[TaskbarTrack],
        *,
        enabled: bool,
        expand_wa: bool,
        reveal_mode: str,
        fs_guard: bool,
        now: float,
        is_animating: bool,
    ) -> None:
        periodic_due = (not is_animating) and (now - self._last_workarea_check_time >= 0.65)
        if periodic_due:
            self._last_workarea_check_time = now

        any_expanded = False
        for tr in tracks:
            if not (enabled and expand_wa):
                tr.work_area_yielded = False
                want_expanded = False
            elif reveal_mode == "dodge":
                fs_blocked = tr.is_fullscreen and fs_guard
                if not tr.work_area_yielded:
                    if tr.anim_target > 0.5 and not fs_blocked:
                        tr.work_area_yielded = True
                else:
                    if (tr.anim_target < 0.5 and tr.progress <= 0.02) or fs_blocked:
                        tr.work_area_yielded = False
                want_expanded = not tr.work_area_yielded
            else:
                tr.work_area_yielded = False
                want_expanded = True

            if want_expanded:
                any_expanded = True

            want_box = tr.mon_full if want_expanded else tr.docked_work
            if tr.applied_work_area != want_box:
                set_work_area(want_box, broadcast=False)
                tr.applied_work_area = want_box
                if tr.is_primary:
                    self._cached_work_area = want_box
                self._reflow_monitor_windows(tr, expand=want_expanded)
            elif periodic_due:
                cur_wa = get_monitor_work_area(tr.hmonitor) or (
                    get_primary_work_area() if tr.is_primary else None
                )
                if cur_wa is not None and cur_wa != want_box:
                    set_work_area(want_box, broadcast=False)
                    if tr.is_primary:
                        self._cached_work_area = want_box
                    self._reflow_monitor_windows(tr, expand=want_expanded)
                elif tr.is_primary and cur_wa is not None:
                    self._cached_work_area = cur_wa

                if tr.is_cloaked_hidden and user32.IsWindow(tr.hwnd):
                    ex = user32.GetWindowLongW(tr.hwnd, GWL_EXSTYLE)
                    need_ex = WS_EX_LAYERED | WS_EX_TRANSPARENT
                    if (ex & need_ex) != need_ex:
                        user32.SetWindowLongW(tr.hwnd, GWL_EXSTYLE, ex | need_ex)
                        user32.SetLayeredWindowAttributes(tr.hwnd, 0, 0, LWA_ALPHA)
                        set_window_rect_region(tr.hwnd, 0, 0, 0, 0, 0, False)

        self._work_area_expanded = any_expanded

    def _tick(self, now: float) -> tuple[bool, bool]:
        dt = min(0.065, now - self._last_tick_time) if self._last_tick_time else 1 / 90
        self._last_tick_time = now
        # Check if any track is currently mid-animation so we skip heavy background polls!
        currently_animating = any(
            abs(t.progress - t.anim_target) > 0.001 for t in self._tracks.values()
        )

        # Watch the actual parent even during an animation. Explorer may replace
        # just the bridge without broadcasting TaskbarCreated or resizing the bar.
        dirty = any(
            tr.layout_ready_at != math.inf and (
                get_window_box(tr.hwnd) != tr.tb_box
                or user32.GetDpiForWindow(tr.hwnd) != tr.dpi
                or (tr.bridge_hwnd and user32.GetParent(tr.bridge_hwnd) != tr.hwnd)
            ) for tr in self._tracks.values()
        )
        waiting = not self._tracks or any(
            not tr.bridge_hwnd or tr.layout_ready_at == math.inf for tr in self._tracks.values()
        )
        if dirty or now - self._last_scan_time >= (0.12 if waiting else 2.0):
            self._scan_taskbars()
            self._last_scan_time = now

        cfg = self.config
        enabled = cfg.enabled
        hide_mode = cfg.hide_mode
        anim_style = cfg.anim_style
        anim_easing = cfg.anim_easing
        anim_duration = max(0.01, cfg.anim_duration_ms / 1000.0)
        trigger_px = cfg.trigger_zone_px
        grace_px = cfg.hover_grace_px
        show_delay = cfg.show_delay_ms / 1000.0
        hide_delay = cfg.hide_delay_ms / 1000.0
        expand_wa = cfg.expand_work_area
        reveal_mode = cfg.reveal_mode
        dodge_max = cfg.smart_dodge_maximized
        dodge_ov = cfg.smart_dodge_overlap
        protect_popups = cfg.protect_shell_popups
        reveal_win = cfg.reveal_on_win_key
        fs_guard = cfg.fullscreen_guard
        per_mon = cfg.per_monitor_independent
        mat_mode = cfg.material_mode
        mat_color = cfg.material_color
        liq_refr = cfg.liquid_refraction
        liq_frost = cfg.liquid_frost
        tb_opacity = cfg.taskbar_opacity
        sync_icons = cfg.sync_icons_style
        rim_glow = cfg.capsule_rim_glow
        idle_dim = cfg.icon_idle_dim
        idle_opac = cfg.icon_idle_opacity
        tb_thick_pct = cfg.taskbar_thickness_pct
        tb_len_pct = cfg.taskbar_length_pct
        float_round = cfg.floating_rounded
        corner_r = cfg.corner_radius
        len_inset = cfg.length_inset_px
        edge_gap = cfg.edge_gap_px
        glow_on = cfg.edge_glow_enabled
        glow_track_cursor = cfg.edge_glow_follow_cursor
        glow_thick = cfg.edge_glow_thickness
        glow_len = cfg.edge_glow_length_pct
        glow_idle_a = cfg.edge_glow_idle_alpha
        glow_hover_a = cfg.edge_glow_hover_alpha
        glow_rgb = (
            self._theme_accent_rgb
            if cfg.edge_glow_follow_theme
            else (
                int(cfg.edge_glow_color[0] * 255),
                int(cfg.edge_glow_color[1] * 255),
                int(cfg.edge_glow_color[2] * 255),
            )
        )
        manual_pinned = self._manual_pinned
        tracks = [tr for tr in self._tracks.values() if now >= tr.layout_ready_at]

        if not tracks:
            return False, False

        primary_tr = next((t for t in tracks if t.is_primary), None)

        # Detect Win key tap
        if enabled and reveal_win and (key_was_pressed(VK_LWIN) or key_was_pressed(VK_RWIN)):
            for tr in tracks:
                tr.force_reveal_until = max(tr.force_reveal_until, now + max(hide_delay, 0.9))

        # O(1) popup detection throttled to 10Hz (skipped during active animation frames)
        if not currently_animating and (now - self._last_popup_check_time >= 0.10):
            self._shell_popup_active = (
                self._is_shell_popup_open_fast() if (enabled and protect_popups) else False
            )
            self._last_popup_check_time = now
        popup_active = self._shell_popup_active

        # Window state checks throttled to 4Hz (skipped during active animation frames)
        if enabled and not currently_animating and (now - self._last_window_check_time >= 0.24):
            need_dodge = hide_mode == "smart_dodge"
            if need_dodge or fs_guard:
                self._detect_window_states(
                    tracks,
                    check_max=need_dodge and dodge_max,
                    check_overlap=need_dodge and dodge_ov,
                    check_fs=fs_guard,
                )
            self._last_window_check_time = now

        cursor = get_cursor_pos()
        if cursor != self._last_cursor:
            self._last_cursor = cursor
            self._motion_until = now + 0.09
        dragging_lmb = key_pressed(VK_LBUTTON)
        any_animating = False
        near_edge = False

        any_mon_triggered = False
        if not per_mon:
            for tr in tracks:
                if compute_edge_distance(cursor, tr.mon_full, tr.edge) <= trigger_px:
                    any_mon_triggered = True
                    break

        mat_sig = (mat_mode, round(mat_color[0], 3), round(mat_color[1], 3), round(mat_color[2], 3), round(mat_color[3], 3))
        mat_changed = mat_sig != self._last_material_sig
        self._last_material_sig = mat_sig

        for tr in tracks:
            preview_active = tr.preview.sync(
                tr.hwnd, tr.mon_full, tr.tb_box, tr.active_box, tr.edge,
                tr.last_bridge_rect if tr.progress > 0.15 else None, cursor,
            )
            keep_open = popup_active or (protect_popups and preview_active)
            dist = compute_edge_distance(cursor, tr.mon_full, tr.edge)
            if dist < (340 if glow_on else 260):
                near_edge = True
            tr.cursor_proximity = max(0.0, min(1.0, 1.0 - (dist / 160.0)))
            glow_prox = max(0.0, min(1.0, 1.0 - (dist / 340.0)))

            if not enabled:
                desired = 1.0
                tr.reason = "已暂停 · 常驻显示"
                tr.hover_enter_time = None
                tr.leave_time = None
            elif manual_pinned:
                desired = 1.0
                tr.reason = "快捷键锁定显现"
                tr.hover_enter_time = None
                tr.leave_time = None
            elif keep_open:
                desired = 1.0
                tr.reason = "交互保护 · 系统弹窗活跃"
                tr.leave_time = None
            elif now < tr.force_reveal_until:
                desired = 1.0
                tr.reason = "按键 / 临时唤出"
                tr.leave_time = None
            elif hide_mode == "manual":
                desired = 0.0
                tr.reason = "手动模式 · 按快捷键呼出"
            elif hide_mode == "smart_dodge" and not tr.has_blocking_window and not tr.is_fullscreen:
                desired = 1.0
                tr.reason = "智能避让 · 桌面无遮挡"
                tr.hover_enter_time = None
                tr.leave_time = None
            else:
                in_trigger = (dist <= trigger_px) or (not per_mon and any_mon_triggered)
                hit_box = tr.active_box if tr.active_box.width > 0 else tr.tb_box
                in_bar = hit_box.contains(cursor[0], cursor[1], margin=grace_px)
                if in_bar:
                    near_edge = True

                if tr.is_fullscreen and fs_guard and tr.progress < 0.05:
                    desired = 0.0
                    tr.reason = "全屏应用防误触"
                    tr.hover_enter_time = None
                elif tr.progress > 0.15 or tr.anim_target > 0.5:
                    if in_bar or in_trigger or (dragging_lmb and hit_box.contains(cursor[0], cursor[1], margin=32)):
                        desired = 1.0
                        tr.leave_time = None
                        tr.reason = "鼠标悬停展开中"
                    else:
                        if tr.leave_time is None:
                            tr.leave_time = now
                        if (now - tr.leave_time) >= hide_delay:
                            desired = 0.0
                            tr.reason = (
                                "智能避让 · 窗口遮挡隐藏"
                                if hide_mode == "smart_dodge"
                                else f"已隐藏 · 监听{EDGE_LABELS_ZH.get(tr.edge, '')}边缘"
                            )
                        else:
                            desired = 1.0
                            near_edge = True
                            remain = int((hide_delay - (now - tr.leave_time)) * 1000)
                            tr.reason = f"准备收起 ({max(0, remain)}ms)"
                else:
                    if in_trigger:
                        near_edge = True
                        if tr.hover_enter_time is None:
                            tr.hover_enter_time = now
                        if (now - tr.hover_enter_time) >= show_delay:
                            desired = 1.0
                            tr.leave_time = None
                            tr.reason = "边缘触发 · 展开任务栏"
                        else:
                            desired = 0.0
                            remain = int((show_delay - (now - tr.hover_enter_time)) * 1000)
                            tr.reason = f"触边蓄力 ({max(0, remain)}ms)"
                    else:
                        tr.hover_enter_time = None
                        desired = 0.0
                        tr.reason = (
                            "智能避让 · 窗口遮挡隐藏"
                            if hide_mode == "smart_dodge"
                            else f"已隐藏 · 监听{EDGE_LABELS_ZH.get(tr.edge, '')}边缘"
                        )

            # Sample the in-flight transition before reversing it. This also
            # avoids dropping the final few pixels at high refresh rates.
            if (tr.anim_target > tr.progress and tr.veil.waiting_for_glass
                    and not tr.veil.has_live_liquid_icons and not tr.veil.native_fallback):
                # Don't spend the reveal animation waiting on the first DIB.
                tr.anim_start_time += dt
            if tr.progress != tr.anim_target:
                t = min(1.0, (now - tr.anim_start_time) / anim_duration)
                tr.progress = tr.anim_target if t >= 1.0 else (
                    tr.anim_start_progress + (tr.anim_target - tr.anim_start_progress)
                    * apply_easing(t, anim_easing)
                )
            if desired != tr.anim_target:
                tr.anim_start_progress = tr.progress
                tr.anim_target = desired
                tr.anim_start_time = now
            if anim_style == "instant":
                tr.progress = tr.anim_target
            moving = tr.progress != tr.anim_target

            # Smooth icon hover brightness wake when idle_dim is enabled
            hit_box_h = tr.active_box if tr.active_box.width > 0 else tr.tb_box
            in_tb_hover = hit_box_h.contains(cursor[0], cursor[1], margin=24)
            target_h_opac = 1.0 if (not idle_dim or in_tb_hover or keep_open) else max(0.25, min(1.0, idle_opac))
            tr.icon_hover_smooth = _smooth_opacity(tr.icon_hover_smooth, target_h_opac, dt)
            moving |= tr.icon_hover_smooth != target_h_opac and tr.progress > 0.005
            any_animating |= moving

            # Clear & Starry/Acrylic modes blend against Veil underlay; Liquid Glass uses pure optical refraction!
            eff_opacity = tb_opacity * tr.icon_hover_smooth
            if mat_mode == "clear":
                eff_opacity = min(eff_opacity, 0.72 * tr.icon_hover_smooth)
            elif mat_mode in ("acrylic", "starry") and tb_opacity > 0.85:
                eff_opacity = 0.85 * tr.icon_hover_smooth

            self._apply_taskbar_visuals(
                tr,
                anim_style=anim_style,
                tb_opacity=eff_opacity,
                tb_thick_pct=tb_thick_pct,
                tb_len_pct=tb_len_pct,
                float_round=float_round,
                corner_r=corner_r,
                len_inset=len_inset,
                edge_gap=edge_gap,
                mat_mode=mat_mode,
                mat_color=mat_color,
                liq_refr=liq_refr,
                liq_frost=liq_frost,
                accent_rgb=self._theme_accent_rgb,
                sync_icons=sync_icons,
                rim_glow=rim_glow,
                mat_changed=mat_changed,
                is_animating=moving,
                cursor_pos=cursor,
                now=now,
            )
            near_edge |= tr.veil.waiting_for_glass

            # Hardware-alpha GDI-cached Edge Peek Glow (~0.015ms!)
            if enabled and glow_on and tr.progress < 0.85 and not (tr.is_fullscreen and fs_guard):
                hide_factor = max(0.0, min(1.0, 1.0 - tr.progress * 1.3))
                a_base = glow_idle_a + (glow_hover_a - glow_idle_a) * (tr.cursor_proximity ** 1.5)
                tr.glow.update(
                    mon=tr.mon_full,
                    edge=tr.edge,
                    length_pct=glow_len,
                    thickness=glow_thick,
                    rgb=glow_rgb,
                    alpha_scale=a_base * hide_factor,
                    cursor_pos=cursor if glow_track_cursor else None,
                    proximity=glow_prox,
                )
            else:
                tr.glow.hide()

        self._sync_monitor_work_areas(
            tracks,
            enabled=enabled,
            expand_wa=expand_wa,
            reveal_mode=reveal_mode,
            fs_guard=fs_guard,
            now=now,
            is_animating=any_animating,
        )

        if now - self._last_history_time >= 0.10:
            self._last_history_time = now
            self._history.append(primary_tr.progress if primary_tr else 1.0)

        if any_animating or near_edge or (now - self._last_snap_publish_time >= 0.08):
            self._last_snap_publish_time = now
            self._publish_snapshot(cursor)

        return any_animating, near_edge

    def _sync_bridge(self, tr: TaskbarTrack, want: tuple[int, int, int, int], now: float) -> bool:
        """Only publish geometry read back from Explorer, including while hidden."""
        bridge = tr.bridge_hwnd
        if not bridge or user32.GetParent(bridge) != tr.hwnd:
            tr.last_bridge_rect = None
            return False
        x, y, w, h = want
        left, top = tr.tb_box.left + x, tr.tb_box.top + y
        target = Box(left, top, left + w, top + h)
        current = get_window_box(bridge)
        if current != target or tr.last_bridge_rect != want:
            tr.preview.reset()
            tr.veil.invalidate_capture()
            tr.last_bridge_rect = None
        if current != target:
            if not current or not current.width or not current.height or is_window_hung(tr.hwnd):
                return False
            if not user32.SetWindowPos(bridge, None, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE):
                return False
            if get_window_box(bridge) != target:
                return False
            # The HWND moves synchronously but XAML can still be painting the
            # previous, full-length arrangement for a compositor frame.
            tr.bridge_ready_at = now + 0.032
        tr.last_bridge_rect = want
        return now >= tr.bridge_ready_at

    def _apply_taskbar_visuals(
        self,
        tr: TaskbarTrack,
        *,
        anim_style: str,
        tb_opacity: float,
        tb_thick_pct: float,
        tb_len_pct: float,
        float_round: bool,
        corner_r: int,
        len_inset: int,
        edge_gap: int,
        mat_mode: str,
        mat_color: list[float],
        liq_refr: float,
        liq_frost: float,
        accent_rgb: tuple[int, int, int],
        sync_icons: bool,
        rim_glow: bool,
        mat_changed: bool,
        is_animating: bool,
        cursor_pos: tuple[int, int],
        now: float,
    ) -> None:
        hwnd = tr.hwnd
        p = 0.0 if tr.progress < 0.0 else (1.0 if tr.progress > 1.0 else tr.progress)
        w = tr.tb_box.width
        h = tr.tb_box.height
        thick_pct = max(0.58, min(1.0, float(tb_thick_pct)))
        len_pct = max(0.40, min(1.0, float(tb_len_pct)))
        vertical = tr.edge in ("left", "right")
        full_span = h if vertical else w
        auto_inset = max(0, (full_span - int(round(full_span * len_pct))) // 2)
        eff_len_inset = auto_inset + (max(0, int(len_inset)) if float_round else 0)

        # 1. Compute target XAML ContentBridge bounds & visible bar/capsule bounds!
        if eff_len_inset > 0:
            if vertical:
                by = min(h // 3, eff_len_inset)
                bh = max(160, h - by * 2)
                by = (h - bh) // 2
                want_bridge = (0, by, w, bh)
            else:
                bx = min(w // 3, eff_len_inset)
                bw = max(220, w - bx * 2)
                bx = (w - bw) // 2
                want_bridge = (bx, 0, bw, h)
        else:
            want_bridge = (0, 0, w, h)

        gap = edge_gap if float_round else 0
        inner_pad = 3 if float_round else 0
        rad = corner_r if float_round else 0
        # Extra inner dome cushion so rounded capsule corners never clip top Weather (-6°) or bottom Date!
        dome_pad = min(16, max(6, int(round(rad * 0.52)))) if (float_round and rad >= 8) else 0
        if vertical:
            cap_top = want_bridge[1]
            cap_bot = want_bridge[1] + want_bridge[3]
            avail_w = max(32, w - gap - inner_pad)
            cap_thick = max(32, int(round(avail_w * thick_pct)))
            if tr.edge == "left":
                cap_left = gap
                cap_right = min(w, cap_left + cap_thick)
            else:
                cap_right = max(32, w - gap)
                cap_left = max(0, cap_right - cap_thick)
            br_y = cap_top + dome_pad
            br_h = max(140, (cap_bot - cap_top) - dome_pad * 2)
            shift_x = ((cap_left + cap_right) // 2 - (w // 2)) if (float_round or thick_pct < 0.995) else 0
            want_bridge = (shift_x, br_y, w, br_h)
        else:
            cap_left = want_bridge[0]
            cap_right = want_bridge[0] + want_bridge[2]
            avail_h = max(28, h - gap - inner_pad)
            cap_thick = max(28, int(round(avail_h * thick_pct)))
            if tr.edge == "top":
                cap_top = gap
                cap_bot = min(h, cap_top + cap_thick)
            else:
                cap_bot = max(28, h - gap)
                cap_top = max(0, cap_bot - cap_thick)
            br_x = cap_left + dome_pad
            br_w = max(200, (cap_right - cap_left) - dome_pad * 2)
            shift_y = ((cap_top + cap_bot) // 2 - (h // 2)) if (float_round or thick_pct < 0.995) else 0
            want_bridge = (br_x, shift_y, br_w, h)

        tr.active_box = Box(
            tr.tb_box.left + cap_left,
            tr.tb_box.top + cap_top,
            tr.tb_box.left + cap_right,
            tr.tb_box.top + cap_bot,
        )
        if tr.edge == "right":
            tr.docked_work = Box(
                tr.mon_full.left,
                tr.mon_full.top,
                min(tr.mon_full.right, tr.tb_box.left + cap_left),
                tr.mon_full.bottom,
            )
        elif tr.edge == "left":
            tr.docked_work = Box(
                max(tr.mon_full.left, tr.tb_box.left + cap_right),
                tr.mon_full.top,
                tr.mon_full.right,
                tr.mon_full.bottom,
            )
        elif tr.edge == "bottom":
            tr.docked_work = Box(
                tr.mon_full.left,
                tr.mon_full.top,
                tr.mon_full.right,
                min(tr.mon_full.bottom, tr.tb_box.top + cap_top),
            )
        else:
            tr.docked_work = Box(
                tr.mon_full.left,
                max(tr.mon_full.top, tr.tb_box.top + cap_bot),
                tr.mon_full.right,
                tr.mon_full.bottom,
            )

        # Explorer can revert a hidden bridge to its original length. Correct
        # it here so Windows chooses the right icon size before the next reveal.
        bridge_ready = self._sync_bridge(tr, want_bridge, now)
        if p <= 0.005:
            tr.veil.hide()
            if not tr.is_cloaked_hidden:
                set_window_rect_region(hwnd, 0, 0, 0, 0, radius=0, redraw=False)
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                want_ex = ex | WS_EX_LAYERED | WS_EX_TRANSPARENT
                if ex != want_ex:
                    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, want_ex)
                user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
                if not user32.IsWindowVisible(hwnd):
                    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                tr.is_layered_win32 = True
                tr.is_clickthrough_win32 = True
                tr.is_cloaked_hidden = True
                tr.is_shown_win32 = False
                tr.last_alpha = 0
                tr.last_rgn_key = (0, 0, 0, 0, 0)
            return

        if anim_style == "curtain":
            alpha_f = (0.35 + 0.65 * p) * tb_opacity
        elif anim_style in ("fade", "hybrid"):
            alpha_f = p * tb_opacity
        else:
            alpha_f = tb_opacity
        veil_alpha_f = alpha_f
        # In Liquid Glass mode, hide Shell_TrayWnd's opaque gray XAML slab (alpha=2 stays 100% clickable!)
        # while our optical lens overlay renders the real refracted desktop + razor-sharp unmixed icons!
        if mat_mode == "liquid_glass" and bridge_ready and not tr.veil.native_fallback:
            alpha_u8 = 2
        else:
            alpha_u8 = max(1, min(255, int(round(alpha_f * 255))))

        cap_w = max(8, cap_right - cap_left)
        cap_h = max(8, cap_bot - cap_top)

        custom_geom = float_round or (thick_pct < 0.995) or (eff_len_inset > 0)
        use_clip = (anim_style in ("curtain", "hybrid") and p < 0.995) or custom_geom
        if not bridge_ready and tr.last_bridge_rect is None:
            use_clip = False
            tr.active_box = tr.tb_box
        rgn_key: tuple | None = None
        veil_clip: tuple[int, int, int, int, int] | None = None
        if use_clip:
            if tr.edge in ("left", "right"):
                depth_factor = (0.24 + 0.76 * p) if anim_style == "hybrid" else p
                cur_depth = max(2, int(round(cap_w * depth_factor))) if (anim_style in ("curtain", "hybrid") and p < 0.995) else cap_w
                if tr.edge == "right":
                    left_x = max(cap_left, cap_right - cur_depth)
                    right_x = max(left_x + 2, cap_right)
                else:
                    left_x = cap_left
                    right_x = min(cap_right, cap_left + cur_depth)
                top_y, bot_y = cap_top, cap_bot
            else:
                depth_factor = (0.24 + 0.76 * p) if anim_style == "hybrid" else p
                cur_depth = max(2, int(round(cap_h * depth_factor))) if (anim_style in ("curtain", "hybrid") and p < 0.995) else cap_h
                if tr.edge == "bottom":
                    top_y = max(cap_top, cap_bot - cur_depth)
                    bot_y = max(top_y + 2, cap_bot)
                else:
                    top_y = cap_top
                    bot_y = min(cap_bot, cap_top + cur_depth)
                left_x, right_x = cap_left, cap_right

            rgn_key = (left_x, top_y, right_x, bot_y, rad)
            if anim_style in ("curtain", "hybrid") and p < 0.995:
                veil_clip = (
                    left_x - cap_left,
                    top_y - cap_top,
                    right_x - cap_left,
                    bot_y - cap_top,
                    rad,
                )

        if tr.is_clickthrough_win32 or tr.is_cloaked_hidden:
            ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if ex & WS_EX_TRANSPARENT:
                ex = ex & ~WS_EX_TRANSPARENT
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
            tr.is_layered_win32 = bool(ex & WS_EX_LAYERED)
            tr.is_clickthrough_win32 = False

        if alpha_u8 < 255:
            if not tr.is_layered_win32:
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongW(
                    hwnd, GWL_EXSTYLE, (ex | WS_EX_LAYERED) & ~WS_EX_TRANSPARENT
                )
                tr.is_layered_win32 = True
            if alpha_u8 != tr.last_alpha:
                user32.SetLayeredWindowAttributes(hwnd, 0, alpha_u8, LWA_ALPHA)
                tr.last_alpha = alpha_u8
        elif tr.last_alpha != 255:
            if tr.is_layered_win32:
                clear_window_layered(hwnd)
                tr.is_layered_win32 = False
            tr.last_alpha = 255

        if rgn_key != tr.last_rgn_key:
            if rgn_key is None:
                clear_window_region(hwnd)
            else:
                set_window_rect_region(hwnd, *rgn_key, redraw=not is_animating)
            tr.last_rgn_key = rgn_key

        if tr.is_cloaked_hidden or not tr.is_shown_win32:
            if not user32.IsWindowVisible(hwnd):
                user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
            )
            tr.is_cloaked_hidden = False
            tr.is_shown_win32 = True

        if not bridge_ready and (mat_mode == "liquid_glass" or custom_geom):
            tr.veil.hide()
            return

        # Update synchronized dual-plane Liquid Glass / Van Gogh Oil-Painting TaskbarGlassVeil!
        tr.veil.update(
            taskbar_hwnd=hwnd,
            tb_box=tr.tb_box,
            mon_box=tr.mon_full,
            cap_left=cap_left,
            cap_top=cap_top,
            screen_x=tr.tb_box.left + cap_left,
            screen_y=tr.tb_box.top + cap_top,
            cap_w=cap_w,
            cap_h=cap_h,
            edge=tr.edge,
            mode=mat_mode,
            rgba=mat_color,
            accent_rgb=accent_rgb,
            radius=rad,
            sync_icons=sync_icons,
            rim_glow=rim_glow,
            floating_rounded=float_round,
            alpha_scale=veil_alpha_f,
            clip_local=veil_clip,
            is_animating=is_animating,
            liquid_refraction=liq_refr,
            liquid_frost=liq_frost,
            cursor_pos=cursor_pos,
            bridge_rect=tr.last_bridge_rect,
            bridge_hwnd=tr.bridge_hwnd,
        )
        if not is_animating:
            if mat_mode not in ("native", "starry", "liquid_glass"):
                if mat_changed or (now - tr.last_material_apply >= 0.65):
                    apply_taskbar_material(hwnd, mat_mode, mat_color)
                    tr.last_material_apply = now
            elif mat_changed:
                apply_taskbar_material(hwnd, "native", mat_color)
                tr.last_material_apply = now

    def _restore_all_win32(self, reset_material: bool = True) -> None:
        with self._lock:
            tracks = list(self._tracks.values())
            docked = self._primary_docked_work

        for tr in tracks:
            tr.preview.reset()
            try:
                tr.glow.destroy()
            except Exception:
                pass
            try:
                tr.veil.destroy()
            except Exception:
                pass
            if user32.IsWindow(tr.hwnd):
                try:
                    if tr.bridge_hwnd and user32.GetParent(tr.bridge_hwnd) == tr.hwnd:
                        user32.SetWindowPos(
                            tr.bridge_hwnd,
                            None,
                            0,
                            0,
                            tr.tb_box.width,
                            tr.tb_box.height,
                            SWP_NOZORDER | SWP_NOACTIVATE,
                        )
                        tr.last_bridge_rect = None
                    clear_window_region(tr.hwnd)
                    clear_window_layered(tr.hwnd)
                    tr.is_layered_win32 = False
                    tr.is_clickthrough_win32 = False
                    tr.is_cloaked_hidden = False
                    if reset_material:
                        apply_taskbar_material(tr.hwnd, "native", [0.0, 0.0, 0.0, 0.0])
                    user32.ShowWindow(tr.hwnd, SW_SHOW)
                    user32.SetWindowPos(
                        tr.hwnd,
                        HWND_TOPMOST,
                        0,
                        0,
                        0,
                        0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                    )
                    tr.is_shown_win32 = True
                    tr.progress = 1.0
                    tr.anim_target = 1.0
                    tr.last_alpha = 255
                    tr.last_rgn_key = None
                except Exception:
                    pass

            try:
                set_work_area(tr.docked_work, broadcast=True)
                tr.applied_work_area = tr.docked_work
                tr.work_area_yielded = False
                self._reflow_monitor_windows(tr, expand=False)
            except Exception:
                pass

        if not tracks and self._work_area_expanded and docked is not None:
            try:
                set_work_area(docked, broadcast=True)
            except Exception:
                pass
        self._work_area_expanded = False
