from __future__ import annotations

import ctypes
import math
import threading
import time
from pathlib import Path
from typing import Any

import glfw
import numpy as np
import OpenGL.GL as gl
from imgui_bundle import hello_imgui, imgui
from PIL import Image, ImageFilter

from . import __app_name__
from .config import CONFIG_PATH, PRESETS, DockVeilConfig, apply_preset
from .engine import EDGE_LABELS_ZH, EngineSnapshot, TaskbarEngine
from .native_tweaks import (
    LOC_TO_EDGE,
    NativeTaskbarSettings,
    open_windows_taskbar_settings,
    read_native_settings,
    restart_explorer,
    set_advanced_bool,
    set_autostart,
    set_search_mode,
    set_system_dark_taskbar,
    set_taskbar_alignment,
    set_taskbar_combine,
    set_taskbar_location,
    set_taskbar_size,
)
from .starry_art import resolve_starry_assets
from .starry_renderer import PALETTES, StarryBackdropRenderer, upload_rgba_texture
from .starry_widgets import (
    GOLD_BRIGHT,
    GOLD_WARM,
    TEAL_GLOW,
    TEXT_IVORY,
    TEXT_SOFT,
    StarryFXEngine,
    draw_crescent_nav,
    draw_shadow_text,
    draw_star_glyph,
    draw_starry_easing_curve,
    draw_starry_frame_graph,
    draw_starry_spatial_stage,
    draw_vector_icon,
    starry_button,
    starry_pills,
    starry_slider_float,
    starry_slider_int,
    starry_toggle,
    u32,
)
from .tray import (
    ID_CREATE_SHORTCUT,
    ID_EMERGENCY_RESTORE,
    ID_LOC_BOTTOM,
    ID_LOC_LEFT,
    ID_LOC_RIGHT,
    ID_LOC_TOP,
    ID_MAT_ACRYLIC,
    ID_MAT_CLEAR,
    ID_MAT_LIQUID,
    ID_MAT_NATIVE,
    ID_MAT_SOLID,
    ID_MAT_STARRY,
    ID_MODE_ALWAYS,
    ID_MODE_DODGE,
    ID_MODE_MANUAL,
    ID_PRESET_FLOAT,
    ID_PRESET_LIQUID,
    ID_PRESET_SMART,
    ID_PRESET_SNAPPY,
    ID_PRESET_ZEN,
    ID_PULSE_REVEAL,
    ID_QUIT,
    ID_RESTART_EXPLORER,
    ID_REVEAL_DODGE,
    ID_REVEAL_OVERLAY,
    ID_TOGGLE_AUTOSTART,
    ID_TOGGLE_ENABLE,
    ID_TOGGLE_GLOW,
    ID_TOGGLE_PIN,
    ID_TOGGLE_ROUND,
    ID_TOGGLE_TOPMOST,
    TrayController,
    create_desktop_shortcut,
)
from .win32_api import (
    DWMWA_BORDER_COLOR,
    DWMWA_WINDOW_CORNER_PREFERENCE,
    DWMWCP_DONOTROUND,
    HWND_NOTOPMOST,
    HWND_TOPMOST,
    HighResSleeper,
    SW_RESTORE,
    SW_SHOW,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
    apply_win32_window_icon,
    dwmapi,
    get_cursor_pos,
    set_app_user_model_id,
    user32,
)

CANVAS_W = 1160.0
CANVAS_H = 652.0

DWMWA_COLOR_NONE = 0xFFFFFFFE

HOTKEY_CHOICES: list[tuple[int, str]] = [
    (0x54, "T"),
    (0x48, "H"),
    (0x44, "D"),
    (0x42, "B"),
    (0xC0, "` (~)"),
    (0x20, "Space"),
    (0x70, "F1"),
    (0x78, "F9"),
    (0x79, "F10"),
]

PRESET_ORDER = ["zen", "liquid", "smart", "snappy", "float_glass"]

_GLFW_KEY_MAP = {
    glfw.KEY_TAB: imgui.Key.tab,
    glfw.KEY_LEFT: imgui.Key.left_arrow,
    glfw.KEY_RIGHT: imgui.Key.right_arrow,
    glfw.KEY_UP: imgui.Key.up_arrow,
    glfw.KEY_DOWN: imgui.Key.down_arrow,
    glfw.KEY_BACKSPACE: imgui.Key.backspace,
    glfw.KEY_DELETE: imgui.Key.delete,
    glfw.KEY_ENTER: imgui.Key.enter,
    glfw.KEY_ESCAPE: imgui.Key.escape,
    glfw.KEY_SPACE: imgui.Key.space,
}


def _palette_accent_rgb(key: str) -> tuple[int, int, int]:
    for k, _, _, rgb in PALETTES:
        if k == key:
            return rgb
    return (246, 206, 94)


def _build_dilated_hit_bytes(mask: np.ndarray) -> tuple[bytes, int, int]:
    """Pre-dilate 2D boolean mask by 1 cell and flatten to O(1) Python bytes lookup table."""
    mh, mw = mask.shape
    img = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
    dilated = img.filter(ImageFilter.MaxFilter(3))
    arr = (np.asarray(dilated, dtype=np.uint8) > 0).astype(np.uint8)
    return arr.tobytes(), mw, mh


class DockVeilApp:
    """
    240Hz-native, ultra-low-overhead Van Gogh Starry Night floating desktop GUI
    with bespoke vector iconography, XAML capsule layout reflow, progressive golden edge glow,
    and full Win11 dark-mode System Tray integration.
    """

    def __init__(self, config: DockVeilConfig, start_minimized: bool = False) -> None:
        if config.material_mode == "blur":
            config.material_mode = "starry"
        self.config = config
        self.engine = TaskbarEngine(config)
        self.start_minimized = start_minimized or config.start_minimized

        self._win: Any = None
        self._app_hwnd: int = 0
        self._window_hidden: bool = False
        self._window_focused: bool = True
        self._should_quit: bool = False
        self._pending_show: bool = False
        self._pending_hide: bool = False
        self._ui_lock = threading.Lock()
        self._notified_tray_once: bool = False

        self._win_pos: tuple[int, int] = (0, 0)
        self._win_size: tuple[int, int] = (1160, 652)
        self._monitor_hz: int = 60
        self._cur_swap_interval: int = 1
        self._last_active_interact_time: float = time.perf_counter()

        self._active_tab: int = 0
        self._native: NativeTaskbarSettings = read_native_settings()
        self._last_native_poll: float = 0.0
        self._dirty_config: bool = False
        self._last_save_time: float = 0.0
        self._last_topmost: bool | None = None
        self._passthrough: bool = False

        self._dragging: bool = False
        self._drag_cursor_start: tuple[int, int] = (0, 0)
        self._drag_win_start: tuple[int, int] = (0, 0)
        self._mouse_smooth: list[float] = [0.0, 0.0]
        self._cursor_uv: tuple[float, float] = (0.5, 0.5)
        self._cursor_glow_smooth: float = 0.0
        self._ripple_uv: tuple[float, float] = (0.5, 0.5)
        self._ripple_time: float = -10.0
        self._hovered_painting: bool = False
        self._fps_smooth: float = 60.0
        self._start_time: float = time.perf_counter()

        self._cached_sec: int = -1
        self._cached_clock_str: str = ""
        self._cached_up_str: str = "00:00"

        self._font_main: Any = None
        self._font_small: Any = None
        self._logo_tex_id: int = 0

        self._fx = StarryFXEngine()
        self._hit_bytes: bytes = b""
        self._hit_w: int = 0
        self._hit_h: int = 0
        self._nav_anchors: list[tuple[float, float]] = []
        self._nav_hit_rects: list[tuple[float, float, float, float]] = []
        self._backdrop: StarryBackdropRenderer | None = None

        self._toast_msg: str = ""
        self._toast_until: float = 0.0

        self.tray = TrayController(
            on_toggle_window=self.request_toggle_window,
            on_show_window=self.request_show_window,
            on_action=self._enqueue_tray_command,
            get_menu_state=self._build_tray_menu_state,
            on_taskbar_created=self.engine.force_rescan,
        )

    # --- Thread-safe external / Tray hooks ---
    def request_toggle_window(self) -> None:
        with self._ui_lock:
            if self._window_hidden:
                self._pending_show = True
                self._pending_hide = False
            elif (
                not self._window_focused
                and self._app_hwnd
                and int(user32.GetForegroundWindow() or 0) != self._app_hwnd
            ):
                self._pending_show = True
                self._pending_hide = False
            else:
                self._pending_hide = True
                self._pending_show = False
        try:
            glfw.post_empty_event()
        except Exception:
            pass

    def request_show_window(self) -> None:
        with self._ui_lock:
            self._pending_show = True
            self._pending_hide = False
        try:
            glfw.post_empty_event()
        except Exception:
            pass

    def request_hide_window(self) -> None:
        with self._ui_lock:
            self._pending_hide = True
            self._pending_show = False
        try:
            glfw.post_empty_event()
        except Exception:
            pass

    def request_quit(self) -> None:
        with self._ui_lock:
            self._should_quit = True
        try:
            glfw.post_empty_event()
        except Exception:
            pass

    def _enqueue_tray_command(self, cmd_id: int) -> None:
        if cmd_id == ID_QUIT:
            self.request_quit()
            return
        self._handle_tray_command(cmd_id)
        try:
            glfw.post_empty_event()
        except Exception:
            pass

    def _build_tray_menu_state(self) -> dict:
        snap = self.engine.get_snapshot()
        tb = snap.taskbars[0] if snap.taskbars else None
        edge = tb.edge if tb else LOC_TO_EDGE.get(self._native.location, "bottom")
        return {
            "window_hidden": self._window_hidden,
            "enabled": self.config.enabled,
            "pinned": snap.manual_pinned,
            "hotkey_label": self._hotkey_label(),
            "hide_mode": self.config.hide_mode,
            "reveal_mode": self.config.reveal_mode,
            "material_mode": self.config.material_mode,
            "edge": edge,
            "edge_glow": self.config.edge_glow_enabled,
            "floating_rounded": self.config.floating_rounded,
            "always_on_top": self.config.gui_always_on_top,
            "autostart": self._native.autostart,
        }

    def _handle_tray_command(self, cmd: int) -> None:
        cfg = self.config
        if cmd == ID_TOGGLE_ENABLE:
            st = self.engine.toggle_enabled()
            self._mark_dirty()
            self.show_toast("全边缘自动隐藏已开启" if st else "自动隐藏已暂停", "ok")
        elif cmd == ID_TOGGLE_PIN:
            p = self.engine.toggle_manual_pin()
            self.show_toast("已临时锁定展开任务栏" if p else "已恢复自动隐藏", "info")
        elif cmd == ID_PULSE_REVEAL:
            self.engine.pulse_reveal(3.0)
        elif cmd in (ID_MODE_ALWAYS, ID_MODE_DODGE, ID_MODE_MANUAL):
            cfg.hide_mode = {
                ID_MODE_ALWAYS: "always",
                ID_MODE_DODGE: "smart_dodge",
                ID_MODE_MANUAL: "manual",
            }[cmd]
            self._mark_dirty()
        elif cmd in (ID_REVEAL_OVERLAY, ID_REVEAL_DODGE):
            cfg.reveal_mode = "dodge" if cmd == ID_REVEAL_DODGE else "overlay"
            self._mark_dirty()
            self.show_toast(
                "已切换为：自动避让出现（隐藏后恢复原大小）"
                if cfg.reveal_mode == "dodge"
                else "已切换为：直接覆盖出现（悬浮不挤压窗口）",
                "ok",
            )
        elif cmd in (
            ID_PRESET_ZEN,
            ID_PRESET_LIQUID,
            ID_PRESET_SMART,
            ID_PRESET_SNAPPY,
            ID_PRESET_FLOAT,
        ):
            pk = {
                ID_PRESET_ZEN: "zen",
                ID_PRESET_LIQUID: "liquid",
                ID_PRESET_SMART: "smart",
                ID_PRESET_SNAPPY: "snappy",
                ID_PRESET_FLOAT: "float_glass",
            }[cmd]
            apply_preset(cfg, pk)
            self._mark_dirty()
            self.show_toast(f"已应用预设：{PRESETS[pk]['name']}", "ok")
        elif cmd in (
            ID_MAT_NATIVE,
            ID_MAT_CLEAR,
            ID_MAT_LIQUID,
            ID_MAT_ACRYLIC,
            ID_MAT_STARRY,
            ID_MAT_SOLID,
        ):
            cfg.material_mode = {
                ID_MAT_NATIVE: "native",
                ID_MAT_CLEAR: "clear",
                ID_MAT_LIQUID: "liquid_glass",
                ID_MAT_ACRYLIC: "acrylic",
                ID_MAT_STARRY: "starry",
                ID_MAT_SOLID: "solid",
            }[cmd]
            self._mark_dirty()
        elif cmd in (ID_LOC_LEFT, ID_LOC_TOP, ID_LOC_RIGHT, ID_LOC_BOTTOM):
            ed = {
                ID_LOC_LEFT: "left",
                ID_LOC_TOP: "top",
                ID_LOC_RIGHT: "right",
                ID_LOC_BOTTOM: "bottom",
            }[cmd]
            set_taskbar_location(ed, restart_explorer_now=False)
            self._native = read_native_settings()
            self.engine.force_rescan()
            self.show_toast(f"已设置停靠至{EDGE_LABELS_ZH[ed]}", "ok")
        elif cmd == ID_TOGGLE_GLOW:
            cfg.edge_glow_enabled = not cfg.edge_glow_enabled
            self._mark_dirty()
        elif cmd == ID_TOGGLE_ROUND:
            cfg.floating_rounded = not cfg.floating_rounded
            self._mark_dirty()
        elif cmd == ID_TOGGLE_TOPMOST:
            cfg.gui_always_on_top = not cfg.gui_always_on_top
            self._mark_dirty()
        elif cmd == ID_TOGGLE_AUTOSTART:
            nv = not self._native.autostart
            if set_autostart(nv, silent_minimized=self.config.start_minimized):
                self._native.autostart = nv
                self.show_toast("已开启开机自动启动" if nv else "已关闭开机自动启动", "ok")
        elif cmd == ID_CREATE_SHORTCUT:
            ok = create_desktop_shortcut()
            if ok:
                self.tray.notify("DockVeil 快捷方式已生成", "已在桌面创建带星夜图标的 DockVeil 快捷方式。")
                self.show_toast("已在桌面生成星夜图标快捷方式", "ok")
        elif cmd == ID_RESTART_EXPLORER:
            restart_explorer()
            self.engine.force_rescan()
        elif cmd == ID_EMERGENCY_RESTORE:
            self.engine.emergency_restore()
            self._mark_dirty()
            self.show_toast("已安全还原任务栏与桌面工作区", "ok")

        if self._dirty_config and self._window_hidden:
            self._save_config_quiet()
        self._sync_tray_status()

    def _sync_tray_status(self) -> None:
        snap = self.engine.get_snapshot()
        tb = snap.taskbars[0] if snap.taskbars else None
        edge_zh = EDGE_LABELS_ZH.get(tb.edge, "") if tb else ""
        self.tray.sync_state(self.config.enabled, edge_zh, self._window_hidden)

    def show_toast(self, msg: str, kind: str = "info", duration: float = 2.6) -> None:
        self._toast_msg = msg
        self._toast_until = time.perf_counter() + duration

    def _mark_dirty(self) -> None:
        self._dirty_config = True
        self._last_save_time = time.perf_counter()

    def _hotkey_label(self) -> str:
        if not self.config.hotkey_enabled:
            return "未启用"
        parts = []
        if self.config.hotkey_ctrl:
            parts.append("Ctrl")
        if self.config.hotkey_alt:
            parts.append("Alt")
        if self.config.hotkey_shift:
            parts.append("Shift")
        key_name = next((lbl for vk, lbl in HOTKEY_CHOICES if vk == self.config.hotkey_vk), "T")
        parts.append(key_name)
        return "+".join(parts)

    # --- Init & Main Loop ---
    def run(self) -> None:
        set_app_user_model_id("DockVeil.StarryTaskbarController.v2")
        assets = resolve_starry_assets()
        raw_mask = np.load(assets.hit_mask)
        self._hit_bytes, self._hit_w, self._hit_h = _build_dilated_hit_bytes(raw_mask)
        self._nav_anchors = assets.nav_anchors
        # Circular medallion hit-boxes along the left crescent moon spine
        self._nav_hit_rects = [
            (ax * CANVAS_W - 26.0, ay * CANVAS_H - 26.0, ax * CANVAS_W + 26.0, ay * CANVAS_H + 26.0)
            for ax, ay in self._nav_anchors
        ]

        if not glfw.init():
            raise RuntimeError("Failed to initialize GLFW")

        try:
            glfw.window_hint(glfw.TRANSPARENT_FRAMEBUFFER, glfw.TRUE)
            glfw.window_hint(glfw.DECORATED, glfw.FALSE)
            glfw.window_hint(glfw.RESIZABLE, glfw.FALSE)
            glfw.window_hint(glfw.SAMPLES, 4)
            glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
            glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
            glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
            glfw.window_hint(glfw.VISIBLE, glfw.FALSE if self.start_minimized else glfw.TRUE)

            mon = glfw.get_primary_monitor()
            xscale, _ = glfw.get_monitor_content_scale(mon) if mon else (1.0, 1.0)
            scale = max(1.0, float(xscale))
            phys_w = int(round(CANVAS_W * scale))
            phys_h = int(round(CANVAS_H * scale))

            if mon:
                vm = glfw.get_video_mode(mon)
                self._monitor_hz = max(60, int(vm.refresh_rate or 60))
            self.engine.set_display_refresh_rate(self._monitor_hz)

            win = glfw.create_window(phys_w, phys_h, __app_name__, None, None)
            if not win:
                raise RuntimeError("Failed to create transparent GLFW window")
            self._win = win
            self._win_size = (phys_w, phys_h)

            if mon:
                vm = glfw.get_video_mode(mon)
                wx = max(0, (vm.size.width - phys_w) // 2)
                wy = max(0, (vm.size.height - phys_h) // 2)
                glfw.set_window_pos(win, wx, wy)
                self._win_pos = (wx, wy)

            assets_root = Path(__file__).resolve().parent.parent / "assets"
            logo_png = assets_root / "logo.png"
            logo_ico = assets_root / "logo.ico"
            if logo_png.exists():
                try:
                    pil_logo = Image.open(logo_png).convert("RGBA")
                    glfw.set_window_icon(
                        win,
                        2,
                        [
                            pil_logo.resize((64, 64), Image.Resampling.LANCZOS),
                            pil_logo.resize((32, 32), Image.Resampling.LANCZOS),
                        ],
                    )
                except Exception:
                    pass

            glfw.make_context_current(win)
            glfw.swap_interval(1)
            self._cur_swap_interval = 1
            hello_imgui.init_gl_loader()

            hwnd = int(glfw.get_win32_window(win))
            self._app_hwnd = hwnd
            self.engine.set_own_gui_hwnd(hwnd)

            if hwnd:
                pref = ctypes.c_int(DWMWCP_DONOTROUND)
                dwmapi.DwmSetWindowAttribute(
                    hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(pref), ctypes.sizeof(pref)
                )
                no_border = ctypes.c_uint32(DWMWA_COLOR_NONE)
                dwmapi.DwmSetWindowAttribute(
                    hwnd, DWMWA_BORDER_COLOR, ctypes.byref(no_border), ctypes.sizeof(no_border)
                )
                if logo_ico.exists():
                    apply_win32_window_icon(hwnd, str(logo_ico))

            self._backdrop = StarryBackdropRenderer(
                main_path=assets.main_tex,
                crescent_path=assets.crescent_tex,
                stars_path=assets.stars_tex,
                fg_path=assets.fg_tex,
            )
            if logo_png.exists():
                self._logo_tex_id = upload_rgba_texture(logo_png, flip_y=False)

            imgui.create_context()
            io = imgui.get_io()
            if hasattr(io, "set_ini_filename"):
                io.set_ini_filename("")
            io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
            self._load_fonts(io, scale)
            self._apply_starry_imgui_style()
            self._install_glfw_callbacks(win)
            imgui.backends.opengl3_init("#version 330")

            self.engine.set_theme_accent_rgb(_palette_accent_rgb(self.config.painting_palette))
            self.engine.start()
            self.tray.start()
            self._window_hidden = self.start_minimized
            self._sync_tray_status()

            self._main_loop()
        finally:
            self._shutdown()

    def _load_fonts(self, io: Any, scale: float) -> None:
        """
        Load full Chinese + Latin serif font stack (ZERO PUA icon font dependency -> ZERO '?' ever!).
        """
        georgia_it = Path("C:/Windows/Fonts/georgiai.ttf")
        zh_serif = Path("C:/Windows/Fonts/STZHONGS.TTF")
        zh_fallback = Path("C:/Windows/Fonts/msyh.ttc")
        zh_font = zh_serif if zh_serif.exists() else zh_fallback

        def _build_family(size_px: float) -> Any:
            cfg_base = imgui.ImFontConfig()
            cfg_base.rasterizer_density = scale
            cfg_base.oversample_h = 2
            cfg_base.oversample_v = 2
            base_path = str(georgia_it) if georgia_it.exists() else str(zh_font)
            f = io.fonts.add_font_from_file_ttf(base_path, size_px, cfg_base)
            if zh_font.exists() and str(zh_font) != base_path:
                cfg_zh = imgui.ImFontConfig()
                cfg_zh.merge_mode = True
                cfg_zh.rasterizer_density = scale
                cfg_zh.oversample_h = 2
                cfg_zh.oversample_v = 2
                io.fonts.add_font_from_file_ttf(str(zh_font), size_px * 1.02, cfg_zh)
            return f

        self._font_main = _build_family(15.8)
        self._font_small = _build_family(13.2)

    def _apply_starry_imgui_style(self) -> None:
        st = imgui.get_style()
        st.window_padding = imgui.ImVec2(0.0, 0.0)
        st.window_border_size = 0.0
        st.frame_rounding = 10.0
        st.popup_rounding = 12.0
        st.scrollbar_rounding = 6.0
        st.scrollbar_size = 7.0
        st.item_spacing = imgui.ImVec2(8.0, 6.0)
        st.frame_padding = imgui.ImVec2(9.0, 5.0)

        sc = st.set_color_
        sc(imgui.Col_.window_bg, imgui.ImVec4(0, 0, 0, 0))
        sc(imgui.Col_.child_bg, imgui.ImVec4(0, 0, 0, 0))
        sc(imgui.Col_.popup_bg, imgui.ImVec4(0.04, 0.11, 0.20, 0.94))
        sc(imgui.Col_.border, imgui.ImVec4(*GOLD_WARM, 0.42))
        sc(imgui.Col_.text, imgui.ImVec4(*TEXT_IVORY, 0.96))
        sc(imgui.Col_.text_disabled, imgui.ImVec4(*TEXT_SOFT, 0.72))
        sc(imgui.Col_.frame_bg, imgui.ImVec4(0.05, 0.14, 0.24, 0.72))
        sc(imgui.Col_.frame_bg_hovered, imgui.ImVec4(0.10, 0.22, 0.34, 0.85))
        sc(imgui.Col_.frame_bg_active, imgui.ImVec4(0.18, 0.28, 0.36, 0.92))
        sc(imgui.Col_.button, imgui.ImVec4(0.06, 0.17, 0.28, 0.65))
        sc(imgui.Col_.button_hovered, imgui.ImVec4(0.24, 0.24, 0.18, 0.78))
        sc(imgui.Col_.button_active, imgui.ImVec4(*GOLD_WARM, 0.48))
        sc(imgui.Col_.header, imgui.ImVec4(*GOLD_WARM, 0.28))
        sc(imgui.Col_.header_hovered, imgui.ImVec4(*GOLD_WARM, 0.42))
        sc(imgui.Col_.header_active, imgui.ImVec4(*GOLD_WARM, 0.58))
        sc(imgui.Col_.scrollbar_bg, imgui.ImVec4(0, 0, 0, 0))
        sc(imgui.Col_.scrollbar_grab, imgui.ImVec4(*GOLD_WARM, 0.35))
        sc(imgui.Col_.scrollbar_grab_hovered, imgui.ImVec4(*GOLD_WARM, 0.65))
        sc(imgui.Col_.scrollbar_grab_active, imgui.ImVec4(*GOLD_BRIGHT, 0.90))
        sc(imgui.Col_.check_mark, imgui.ImVec4(*GOLD_BRIGHT, 1.0))

    def _install_glfw_callbacks(self, win: Any) -> None:
        io = imgui.get_io()

        def on_win_pos(_w, x, y):
            self._win_pos = (int(x), int(y))

        def on_win_size(_w, w, h):
            if w > 0 and h > 0:
                self._win_size = (int(w), int(h))

        def on_mouse_pos(_w, xpos, ypos):
            ww, wh = self._win_size
            if ww > 0 and wh > 0:
                io.add_mouse_pos_event(float(xpos) * CANVAS_W / ww, float(ypos) * CANVAS_H / wh)
            self._last_active_interact_time = time.perf_counter()

        def on_mouse_btn(_w, button, action, _mods):
            if 0 <= button < 5:
                io.add_mouse_button_event(button, action == glfw.PRESS)
            self._last_active_interact_time = time.perf_counter()

        def on_scroll(_w, xoff, yoff):
            io.add_mouse_wheel_event(float(xoff), float(yoff))
            self._last_active_interact_time = time.perf_counter()

        def on_focus(_w, focused):
            foc = bool(focused)
            self._window_focused = foc
            io.add_focus_event(foc)
            if foc:
                self._last_active_interact_time = time.perf_counter()

        def on_char(_w, codepoint):
            io.add_input_character(codepoint)

        def on_key(_w, key, _scancode, action, mods):
            self._last_active_interact_time = time.perf_counter()
            if key == glfw.KEY_ESCAPE and action == glfw.PRESS:
                if self.config.close_to_tray:
                    self.request_hide_window()
                return
            if key in _GLFW_KEY_MAP:
                io.add_key_event(_GLFW_KEY_MAP[key], action != glfw.RELEASE)
            io.add_key_event(imgui.Key.mod_ctrl, bool(mods & glfw.MOD_CONTROL))
            io.add_key_event(imgui.Key.mod_shift, bool(mods & glfw.MOD_SHIFT))
            io.add_key_event(imgui.Key.mod_alt, bool(mods & glfw.MOD_ALT))

        glfw.set_window_pos_callback(win, on_win_pos)
        glfw.set_window_size_callback(win, on_win_size)
        glfw.set_cursor_pos_callback(win, on_mouse_pos)
        glfw.set_mouse_button_callback(win, on_mouse_btn)
        glfw.set_scroll_callback(win, on_scroll)
        glfw.set_window_focus_callback(win, on_focus)
        glfw.set_char_callback(win, on_char)
        glfw.set_key_callback(win, on_key)

    def _update_passthrough_and_drag(self, cx: int, cy: int) -> bool:
        """
        O(1) single-byte hit-mask lookup + nav capsule union (~2us, zero numpy overhead).
        Returns True if cursor is currently hovering over painted pixels or crescent capsules.
        """
        win = self._win
        if not win or self._window_hidden:
            return False
        wx, wy = self._win_pos
        ww, wh = self._win_size
        if ww <= 0 or wh <= 0:
            return False

        if self._dragging:
            if not (user32.GetAsyncKeyState(0x01) & 0x8000):
                self._dragging = False
            else:
                nx = self._drag_win_start[0] + (cx - self._drag_cursor_start[0])
                ny = self._drag_win_start[1] + (cy - self._drag_cursor_start[1])
                glfw.set_window_pos(win, nx, ny)
                self._win_pos = (nx, ny)
                return True

        lx = (cx - wx) / ww
        ly = (cy - wy) / wh
        in_rect = 0.0 <= lx < 1.0 and 0.0 <= ly < 1.0

        if self._hit_bytes and not imgui.is_popup_open("", imgui.PopupFlags_.any_popup):
            if in_rect:
                ix = int(lx * self._hit_w)
                iy = int(ly * self._hit_h)
                inside = self._hit_bytes[iy * self._hit_w + ix] != 0
                if not inside and lx < 0.25:
                    cvx, cvy = lx * CANVAS_W, ly * CANVAS_H
                    for rx0, ry0, rx1, ry1 in self._nav_hit_rects:
                        if rx0 <= cvx <= rx1 and ry0 <= cvy <= ry1:
                            inside = True
                            break
                want_pt = not inside
                if want_pt != self._passthrough:
                    glfw.set_window_attrib(
                        win, glfw.MOUSE_PASSTHROUGH, glfw.TRUE if want_pt else glfw.FALSE
                    )
                    self._passthrough = want_pt
                return inside
            if self._passthrough:
                glfw.set_window_attrib(win, glfw.MOUSE_PASSTHROUGH, glfw.FALSE)
                self._passthrough = False
            return False
        return in_rect

    def _hide_to_tray(self) -> None:
        if not self._win:
            return
        glfw.hide_window(self._win)
        self._window_hidden = True
        self._dragging = False
        if self._dirty_config:
            self._save_config_quiet()
        self._sync_tray_status()
        if self.config.tray_notify_on_hide and not self._notified_tray_once:
            self._notified_tray_once = True
            self.tray.notify(
                "DockVeil 已隐藏至系统托盘",
                "全边缘自动隐藏正在后台零占用运行。单击托盘图标唤出星夜面板，中键暂停，右键打开快捷菜单。",
            )

    def _show_from_tray(self) -> None:
        if not self._win:
            return
        glfw.show_window(self._win)
        glfw.focus_window(self._win)
        if self._app_hwnd:
            user32.ShowWindow(self._app_hwnd, SW_SHOW)
            user32.ShowWindow(self._app_hwnd, SW_RESTORE)
            user32.SetForegroundWindow(self._app_hwnd)
        self._window_hidden = False
        self._window_focused = True
        self._last_active_interact_time = time.perf_counter()
        self._sync_tray_status()

    def _main_loop(self) -> None:
        win = self._win
        io = imgui.get_io()
        sleeper = HighResSleeper()
        last_t = time.perf_counter()
        eco_divisor = max(1, round(self._monitor_hz / 60.0))

        try:
            while not self._should_quit:
                if glfw.window_should_close(win):
                    if self.config.close_to_tray and not self._should_quit:
                        glfw.set_window_should_close(win, glfw.FALSE)
                        self._hide_to_tray()
                    else:
                        break

                with self._ui_lock:
                    do_show = self._pending_show
                    do_hide = self._pending_hide
                    self._pending_show = False
                    self._pending_hide = False

                if do_hide and not self._window_hidden:
                    self._hide_to_tray()
                elif do_show:
                    self._show_from_tray()

                # True 0.00% GPU / 0.00% CPU blocking sleep while docked in System Tray!
                if self._window_hidden:
                    glfw.wait_events()
                    last_t = time.perf_counter()
                    continue

                glfw.poll_events()
                frame_start = time.perf_counter()
                dt = max(0.0005, min(0.05, frame_start - last_t))
                last_t = frame_start
                self._fps_smooth = self._fps_smooth * 0.92 + (1.0 / dt) * 0.08

                if self._app_hwnd and self._last_topmost != self.config.gui_always_on_top:
                    z = HWND_TOPMOST if self.config.gui_always_on_top else HWND_NOTOPMOST
                    user32.SetWindowPos(
                        self._app_hwnd, z, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
                    )
                    self._last_topmost = self.config.gui_always_on_top

                cx, cy = get_cursor_pos()
                hovered_painting = self._update_passthrough_and_drag(cx, cy)
                self._hovered_painting = hovered_painting
                if hovered_painting or self._dragging:
                    self._last_active_interact_time = frame_start

                # Adaptive 3-Gear Frame Governor (keep full 240Hz whenever Spatial Meteor Stage is open!)
                in_eco = (
                    self.config.adaptive_eco_fps
                    and self._active_tab != 1
                    and not self._window_focused
                    and not hovered_painting
                    and (frame_start - self._last_active_interact_time > 2.2)
                )
                want_swap = eco_divisor if in_eco else 1
                if want_swap != self._cur_swap_interval:
                    glfw.swap_interval(want_swap)
                    self._cur_swap_interval = want_swap

                mp = io.mouse_pos
                if 0.0 <= mp.x <= CANVAS_W and 0.0 <= mp.y <= CANVAS_H:
                    tx = (mp.x / CANVAS_W) * 2.0 - 1.0
                    ty = (mp.y / CANVAS_H) * 2.0 - 1.0
                    self._cursor_uv = (mp.x / CANVAS_W, 1.0 - (mp.y / CANVAS_H))
                else:
                    tx, ty = 0.0, 0.0
                s_k = 1.0 - math.exp(-8.0 * dt)
                self._mouse_smooth[0] += (tx - self._mouse_smooth[0]) * s_k
                self._mouse_smooth[1] += (ty - self._mouse_smooth[1]) * s_k

                want_glow = 1.0 if hovered_painting else 0.0
                self._cursor_glow_smooth += (want_glow - self._cursor_glow_smooth) * (
                    1.0 - math.exp(-10.0 * dt)
                )

                ripple_age = (
                    (frame_start - self._ripple_time)
                    if (self.config.fx_click_ripple and self._ripple_time > 0.0)
                    else -1.0
                )
                if ripple_age > 0.90:
                    ripple_age = -1.0

                fb_w, fb_h = glfw.get_framebuffer_size(win)
                if fb_w <= 0 or fb_h <= 0:
                    sleeper.sleep(0.03)
                    continue

                gl.glViewport(0, 0, fb_w, fb_h)
                gl.glClearColor(0.0, 0.0, 0.0, 0.0)
                gl.glClear(gl.GL_COLOR_BUFFER_BIT)

                if self._backdrop is not None:
                    self._backdrop.render(
                        t_now=frame_start - self._start_time,
                        mouse_norm=(self._mouse_smooth[0], self._mouse_smooth[1]),
                        cursor_uv=self._cursor_uv,
                        cursor_glow=self._cursor_glow_smooth,
                        ripple=(self._ripple_uv[0], self._ripple_uv[1], ripple_age),
                        paint_flow=self.config.fx_paint_flow,
                        parallax=self.config.fx_parallax,
                        starlight=self.config.fx_starlight,
                        palette_key=self.config.painting_palette,
                    )

                io.display_size = imgui.ImVec2(CANVAS_W, CANVAS_H)
                io.display_framebuffer_scale = imgui.ImVec2(fb_w / CANVAS_W, fb_h / CANVAS_H)
                io.delta_time = dt

                imgui.backends.opengl3_new_frame()
                imgui.new_frame()
                self._render_canvas_ui(frame_start, dt, cx, cy)
                imgui.render()

                gl.glEnable(gl.GL_BLEND)
                gl.glBlendFuncSeparate(
                    gl.GL_SRC_ALPHA,
                    GL_ONE_MINUS_SRC := gl.GL_ONE_MINUS_SRC_ALPHA,
                    gl.GL_ONE,
                    GL_ONE_MINUS_SRC,
                )
                imgui.backends.opengl3_render_draw_data(imgui.get_draw_data())

                glfw.swap_buffers(win)

                target_hz = 60 if in_eco else self._monitor_hz
                min_frame_s = 1.0 / max(60, target_hz + 8)
                elapsed = time.perf_counter() - frame_start
                if elapsed < min_frame_s:
                    sleeper.sleep(min_frame_s - elapsed)

                cur_sec = int(frame_start)
                if cur_sec != self._cached_sec:
                    self._cached_sec = cur_sec
                    self._cached_clock_str = time.strftime("%H:%M:%S")
                    up_s = int(frame_start - self._start_time)
                    self._cached_up_str = f"{up_s // 60:02d}:{up_s % 60:02d}"
                    self._sync_tray_status()

                if self._dirty_config and (frame_start - self._last_save_time >= 0.4):
                    self._save_config_quiet()
        finally:
            sleeper.close()

    def _save_config_quiet(self) -> None:
        try:
            self.config.save(CONFIG_PATH)
        except Exception:
            pass
        self._dirty_config = False

    def _shutdown(self) -> None:
        self._save_config_quiet()
        try:
            self.tray.stop()
        except Exception:
            pass
        try:
            self.engine.stop()
        except Exception:
            pass
        if self._logo_tex_id:
            try:
                gl.glDeleteTextures([self._logo_tex_id])
            except Exception:
                pass
            self._logo_tex_id = 0
        if self._backdrop is not None:
            self._backdrop.destroy()
            self._backdrop = None
        try:
            imgui.backends.opengl3_shutdown()
            imgui.destroy_context()
        except Exception:
            pass
        if self._win is not None:
            try:
                glfw.destroy_window(self._win)
            except Exception:
                pass
            self._win = None
        try:
            glfw.terminate()
        except Exception:
            pass

    # --- Full-Canvas Transparent ImGui Layout ---
    def _render_canvas_ui(self, now: float, dt: float, phys_cx: int, phys_cy: int) -> None:
        snap = self.engine.get_snapshot()
        t_anim = now - self._start_time

        imgui.set_next_window_pos(imgui.ImVec2(0.0, 0.0))
        imgui.set_next_window_size(imgui.ImVec2(CANVAS_W, CANVAS_H))
        wflags = (
            imgui.WindowFlags_.no_title_bar
            | imgui.WindowFlags_.no_resize
            | imgui.WindowFlags_.no_move
            | imgui.WindowFlags_.no_scrollbar
            | imgui.WindowFlags_.no_scroll_with_mouse
            | imgui.WindowFlags_.no_background
            | imgui.WindowFlags_.no_bring_to_front_on_focus
        )
        imgui.begin("##starry_root", None, wflags)
        dl = imgui.get_window_draw_list()

        mp = imgui.get_io().mouse_pos
        self._fx.update_and_draw_background(
            dl,
            CANVAS_W,
            CANVAS_H,
            dt,
            t_anim,
            (mp.x, mp.y),
            show_stardust=self.config.fx_stardust,
            show_meteors=self.config.fx_shooting_stars,
            show_constellations=self.config.fx_constellations,
        )

        # Trigger GPU oil-paint click ripple + click nova on ANY click over the painted canvas!
        if (
            imgui.is_mouse_clicked(0)
            and self._hovered_painting
            and 0.0 <= mp.x <= CANVAS_W
            and 0.0 <= mp.y <= CANVAS_H
        ):
            nx, ny = mp.x / CANVAS_W, mp.y / CANVAS_H
            self._ripple_uv = (nx, 1.0 - ny)
            self._ripple_time = now
            if not imgui.is_any_item_hovered():
                self._fx.spawn_toggle_burst(nx, ny, count=8)
                if 0.22 <= nx <= 0.49 and 0.14 <= ny <= 0.60 and self.config.fx_shooting_stars:
                    self._fx.spawn_meteor_shower(nx, ny, count=3)

        # 6 Circular Starry Crescent Icon Medallions (Pure Vector Icons + Rich Long-Form Hover Card!)
        nav_items = [
            (
                "nav_overview",
                "星夜总览 · 核心功能开关矩阵",
                "集中掌控全边缘自动隐藏、释放桌面工作区、唤出覆盖/避让方式、开机自动启动、悬浮油画胶囊重排、星夜琉璃材质、应用图标联动及画境动态特效。",
            ),
            (
                "nav_spatial",
                "空间停靠 · 240Hz 实时流星光标监视台",
                "零延迟映射物理桌面鼠标位置并绘制三层渐变流星彗尾与渐进呼吸金边预览；支持一键切换左、上、右、下停靠位置与四大场景预设。",
            ),
            (
                "nav_motion",
                "动效延时 · 唤出覆盖/避让与缓动曲线",
                "自由选择任务栏直接覆盖出现或自动避让出现（隐藏后恢复窗口原大小），精细调节边缘触发厚度、唤出/收起延迟、动画时长、弹性缓动曲线及全局热键。",
            ),
            (
                "nav_material",
                "材质微光 · 任务栏高度/长宽定制与晨晖柳絮光效",
                "独立控制任务栏高度/厚度与长度比例、轻盈圆角悬浮胶囊（绝不强制捆绑材质）、五种琉璃质感以及随微风与鼠标气流飘浮的丁达尔柳絮边缘光效。",
            ),
            (
                "nav_native",
                "Win11 原生 · 26H2 系统任务栏深度设置",
                "直接控制系统级任务栏图标居中/靠左对齐、紧凑小图标尺寸、按钮合并规则、搜索栏形态与系统组件入口。",
            ),
            (
                "nav_art",
                "画境偏好 · 五大梵高油画色调与系统集成",
                "切换五种名画色彩心境、鼠标星轨与点击油画波纹、失焦智能省电、系统托盘行为，并支持一键生成桌面星夜快捷方式。",
            ),
        ]
        new_tab = draw_crescent_nav(
            dl,
            CANVAS_W,
            CANVAS_H,
            self._nav_anchors,
            nav_items,
            self._active_tab,
            t_anim,
            self._fx,
        )
        if new_tab != self._active_tab:
            self._active_tab = new_tab
            self._fx.taps += 1
            if new_tab in (0, 3, 4, 5):
                self._native = read_native_settings()

        zone_x = CANVAS_W * 0.506
        zone_y = CANVAS_H * 0.210
        zone_w = CANVAS_W * 0.356
        zone_h = CANVAS_H * 0.550

        dl.add_rect_filled(
            imgui.ImVec2(zone_x - 12.0, zone_y - 6.0),
            imgui.ImVec2(zone_x + zone_w + 10.0, zone_y + zone_h + 8.0),
            u32(0.02, 0.08, 0.16, 0.34),
            24.0,
        )

        self._render_top_telemetry(dl, zone_x, zone_y, zone_w, snap, phys_cx, phys_cy, t_anim)

        div_y = zone_y + 42.0
        dl.add_line(
            imgui.ImVec2(zone_x, div_y),
            imgui.ImVec2(zone_x + zone_w, div_y),
            u32(*GOLD_BRIGHT, 0.26),
            1.0,
        )

        body_y = div_y + 9.0
        body_h = zone_h - 85.0
        imgui.set_cursor_screen_pos(imgui.ImVec2(zone_x, body_y))
        if imgui.begin_child("##starry_body", imgui.ImVec2(zone_w, body_h), 0):
            inner_w = zone_w - 8.0
            if self._active_tab == 0:
                self._page_starlight_matrix(snap, inner_w)
            elif self._active_tab == 1:
                self._page_spatial_dock(snap, inner_w, t_anim, dt, phys_cx, phys_cy)
            elif self._active_tab == 2:
                self._page_motion_timing(inner_w, t_anim)
            elif self._active_tab == 3:
                self._page_material_glow(inner_w)
            elif self._active_tab == 4:
                self._page_native_26h2(inner_w)
            else:
                self._page_art_preferences(snap, inner_w)
        imgui.end_child()

        self._render_bottom_bar(dl, zone_x, zone_y + zone_h - 28.0, zone_w, snap)
        self._render_toast(dl, zone_x, zone_y + zone_h + 14.0, zone_w, now)

        # Foreground 240Hz Starlight Comet Cursor Trail & Expanding Click Nova Rings!
        fg_dl = imgui.get_foreground_draw_list()
        self._fx.draw_foreground_cursor_fx(
            fg_dl,
            CANVAS_W,
            CANVAS_H,
            dt,
            t_anim,
            (mp.x, mp.y),
            self._hovered_painting,
            show_trail=self.config.fx_cursor_trail,
            show_novas=self.config.fx_click_ripple,
        )

        if (
            imgui.is_mouse_clicked(0)
            and not imgui.is_any_item_hovered()
            and not imgui.is_any_item_active()
            and not self._passthrough
            and self._win is not None
        ):
            self._dragging = True
            self._drag_cursor_start = (phys_cx, phys_cy)
            self._drag_win_start = self._win_pos

        imgui.end()

    def _render_top_telemetry(
        self,
        dl,
        x: float,
        y: float,
        w: float,
        snap: EngineSnapshot,
        cx: int,
        cy: int,
        t_anim: float,
    ) -> None:
        tb = snap.taskbars[0] if snap.taskbars else None
        edge_zh = EDGE_LABELS_ZH.get(tb.edge, "未知") if tb else "未检测"
        state_zh = (
            "已暂停"
            if not snap.enabled
            else ("锁定" if snap.manual_pinned else ("隐藏中" if (tb and tb.progress < 0.1) else "显现"))
        )

        title_x = x
        if self._logo_tex_id:
            lr = 9.5
            lcx, lcy = x + lr, y + 7.5
            pulse = 0.5 + 0.5 * math.sin(t_anim * 2.5)
            dl.add_circle_filled(
                imgui.ImVec2(lcx, lcy), lr + 2.5, u32(*GOLD_WARM, 0.18 + 0.12 * pulse), 18
            )
            dl.add_image(
                imgui.ImTextureRef(self._logo_tex_id),
                imgui.ImVec2(lcx - lr, lcy - lr),
                imgui.ImVec2(lcx + lr, lcy + lr),
            )
            title_x = x + lr * 2.0 + 6.0

        actions = [
            ("eye", "临时唤出任务栏 (2.5秒)", "reveal"),
            ("pin", f"锁定/解锁常驻显现 ({self._hotkey_label()})", "pin"),
            ("rotate", "重新扫描显示器与任务栏状态", "rescan"),
            ("shield", "安全还原：立即显示原生任务栏并恢复默认工作区与布局", "restore"),
            ("tray", "收起至系统托盘（0% GPU 后台静默驻留）", "tray"),
            ("power", "彻底退出 DockVeil（自动安全恢复任务栏与工作区）", "quit"),
        ]
        if self._font_small is not None:
            imgui.push_font(self._font_small, 13.2)

        draw_shadow_text(
            dl, imgui.ImVec2(title_x, y), f"DockVeil · {edge_zh}{state_zh}", u32(*GOLD_BRIGHT, 0.98)
        )

        btn_s = 21.0
        btn_gap = 4.0
        bx = x + w - len(actions) * (btn_s + btn_gap) + btn_gap
        for ic_kind, tip, act in actions:
            imgui.set_cursor_screen_pos(imgui.ImVec2(bx, y - 2.0))
            hit = imgui.invisible_button(f"##top_{act}", imgui.ImVec2(btn_s, btn_s))
            hov = imgui.is_item_hovered()
            if hov:
                imgui.set_mouse_cursor(imgui.MouseCursor_.hand)
            active_pin = act == "pin" and snap.manual_pinned
            is_quit = act == "quit"
            ccx, ccy = bx + btn_s * 0.5, y + btn_s * 0.5 - 2.0
            if hov or active_pin:
                bg_c = (
                    u32(0.85, 0.24, 0.30, 0.26)
                    if (is_quit and hov)
                    else u32(*GOLD_WARM, 0.28 if active_pin else 0.18)
                )
                dl.add_circle_filled(imgui.ImVec2(ccx, ccy), 10.5, bg_c, 14)
            if is_quit and hov:
                icol = u32(1.0, 0.56, 0.60, 1.0)
                sub_col = icol
            else:
                icol = u32(*GOLD_BRIGHT, 1.0) if (hov or active_pin) else u32(*TEXT_SOFT, 0.88)
                sub_col = u32(*GOLD_BRIGHT, 1.0)
            draw_vector_icon(dl, ic_kind, ccx, ccy, 6.2, icol, sub_col, t_anim)
            if hov:
                imgui.set_tooltip(tip)
            if hit:
                self._fx.taps += 1
                if act == "reveal":
                    self.engine.pulse_reveal(2.5)
                    self.show_toast("已唤出任务栏 2.5 秒", "info")
                elif act == "pin":
                    p = self.engine.toggle_manual_pin()
                    self.show_toast("已锁定展开任务栏" if p else "已恢复自动隐藏", "info")
                elif act == "rescan":
                    self.engine.force_rescan()
                    self._native = read_native_settings()
                    self.show_toast("已重新扫描任务栏状态", "ok")
                elif act == "restore":
                    self.engine.emergency_restore()
                    self._mark_dirty()
                    self.show_toast("已安全还原原生任务栏与布局", "ok")
                elif act == "tray":
                    self.request_hide_window()
                elif act == "quit":
                    self.request_quit()
            bx += btn_s + btn_gap

        wa = snap.primary_work_area
        clock_s = self._cached_clock_str or time.strftime("%H:%M:%S")
        tele = (
            f"{int(round(self._fps_smooth))} fps   Play {self._cached_up_str}   "
            f"{clock_s}   {wa.width}×{wa.height}   ({cx},{cy})   Taps:{self._fx.taps}"
        )
        draw_shadow_text(dl, imgui.ImVec2(x, y + 20.0), tele, u32(*TEXT_IVORY, 0.84))

        if self._font_small is not None:
            imgui.pop_font()

    def _render_bottom_bar(self, dl, x: float, y: float, w: float, snap: EngineSnapshot) -> None:
        # Bottom-Left: Dedicated Favorite Star ('收藏') — left-click cycles/recalls favorites, right-click bookmarks current setup!
        imgui.set_cursor_screen_pos(imgui.ImVec2(x, y))
        hit_star = imgui.invisible_button("##bot_favorite", imgui.ImVec2(28.0, 24.0))
        hov_s = imgui.is_item_hovered()
        r_click = hov_s and imgui.is_mouse_clicked(1)
        if hov_s:
            imgui.set_mouse_cursor(imgui.MouseCursor_.hand)

        has_fav = getattr(self, "_custom_favorite", None) is not None
        draw_star_glyph(
            dl,
            x + 12.0,
            y + 12.0,
            6.6 if hov_s else 6.1,
            filled=(hov_s or has_fav),
            angle_rad=0.26 if hov_s else 0.0,
        )
        if hov_s:
            fav_hint = "（已存个人收藏）" if has_fav else ""
            imgui.set_tooltip(
                f"收藏与场景切换{fav_hint}：\n· 左键点击：循环切换收藏预设（沉浸专注 / 智能避让 / 极客瞬显 / 悬浮琉璃）\n· 右键点击：将当前所有配置保存为个人星夜收藏"
            )
        if r_click:
            self._custom_favorite = self.config.to_dict()
            self._fx.spawn_toggle_burst((x + 12.0) / CANVAS_W, (y + 12.0) / CANVAS_H, count=14)
            self.show_toast("已收藏当前星夜配置（左键循环可随时唤回）", "ok")
        elif hit_star:
            order = (["__fav__"] + PRESET_ORDER) if has_fav else PRESET_ORDER
            cur_idx = getattr(self, "_preset_cycle_idx", -1)
            nxt = (cur_idx + 1) % len(order)
            self._preset_cycle_idx = nxt
            pkey = order[nxt]
            if pkey == "__fav__" and has_fav:
                restored = DockVeilConfig.from_dict(self._custom_favorite)
                for fname in restored.__dataclass_fields__:
                    setattr(self.config, fname, getattr(restored, fname))
                self.engine.set_theme_accent_rgb(_palette_accent_rgb(self.config.painting_palette))
                self.show_toast("已应用你的个人星夜收藏配置", "ok")
            else:
                apply_preset(self.config, pkey)
                self.show_toast(f"已切换收藏预设：{PRESETS[pkey]['name']}", "ok")
            self._mark_dirty()
            self._fx.spawn_toggle_burst((x + 12.0) / CANVAS_W, (y + 12.0) / CANVAS_H)

        # Persistent Per-Page Reset Button (left-click resets active page, right-click resets all pages)
        page_names = ("星夜总览", "空间停靠", "动效延时", "材质微光", "Win11 原生", "画境偏好")
        cur_p_idx = max(0, min(len(page_names) - 1, int(self._active_tab)))
        cur_p_name = page_names[cur_p_idx]
        imgui.set_cursor_screen_pos(imgui.ImVec2(x + 34.0, y + 1.0))
        hit_rst = starry_button(
            "bot_rst_page",
            "恢复本页默认",
            122.0,
            22.0,
            icon_kind="rotate",
        )
        hov_rst = imgui.is_item_hovered()
        r_rst = hov_rst and imgui.is_mouse_clicked(1)
        if hov_rst:
            imgui.set_tooltip(
                f"将当前「{cur_p_name}」页的参数恢复为出厂默认值\n· 右键点击：将全部页面的所有参数一键恢复默认"
            )
        if r_rst:
            self._reset_all_defaults()
            self._fx.spawn_toggle_burst((x + 95.0) / CANVAS_W, (y + 12.0) / CANVAS_H, count=14)
        elif hit_rst:
            self._reset_page_defaults(cur_p_idx)
            self._fx.spawn_toggle_burst((x + 95.0) / CANVAS_W, (y + 12.0) / CANVAS_H, count=10)

        if self.config.fx_frame_graph:
            gw = min(175.0, w - 166.0)
            if gw >= 72.0:
                draw_starry_frame_graph(dl, x + w - gw, y + 3.0, gw, 18.0, snap.activity_history)

    def _reset_page_defaults(self, page_idx: int, include_registry: bool = True) -> None:
        defaults = DockVeilConfig()
        page_fields: dict[int, tuple[str, ...]] = {
            0: (
                "enabled",
                "expand_work_area",
                "reveal_mode",
                "hide_mode",
                "fullscreen_guard",
                "protect_shell_popups",
                "edge_glow_enabled",
                "floating_rounded",
                "material_mode",
                "sync_icons_style",
                "gui_always_on_top",
                "adaptive_eco_fps",
                "fx_paint_flow",
                "fx_parallax",
                "fx_shooting_stars",
                "fx_cursor_trail",
            ),
            1: (
                "expand_work_area",
                "reveal_mode",
                "trigger_zone_px",
                "taskbar_thickness_pct",
                "taskbar_length_pct",
                "floating_rounded",
                "corner_radius",
                "length_inset_px",
                "edge_gap_px",
                "material_mode",
                "capsule_rim_glow",
                "edge_glow_enabled",
            ),
            2: (
                "hide_mode",
                "reveal_mode",
                "anim_style",
                "anim_easing",
                "anim_duration_ms",
                "trigger_zone_px",
                "show_delay_ms",
                "hide_delay_ms",
                "hover_grace_px",
                "hotkey_enabled",
                "hotkey_ctrl",
                "hotkey_alt",
                "hotkey_shift",
                "hotkey_vk",
            ),
            3: (
                "material_mode",
                "material_color",
                "liquid_refraction",
                "liquid_frost",
                "taskbar_opacity",
                "sync_icons_style",
                "capsule_rim_glow",
                "icon_idle_dim",
                "icon_idle_opacity",
                "taskbar_thickness_pct",
                "taskbar_length_pct",
                "floating_rounded",
                "corner_radius",
                "length_inset_px",
                "edge_gap_px",
                "edge_glow_enabled",
                "edge_glow_thickness",
                "edge_glow_length_pct",
                "edge_glow_idle_alpha",
                "edge_glow_hover_alpha",
                "edge_glow_color",
                "edge_glow_follow_theme",
            ),
            4: (
                "taskbar_thickness_pct",
                "taskbar_length_pct",
            ),
            5: (
                "painting_palette",
                "fx_starlight",
                "fx_paint_flow",
                "fx_parallax",
                "fx_shooting_stars",
                "fx_stardust",
                "fx_constellations",
                "fx_frame_graph",
                "fx_cursor_trail",
                "fx_click_ripple",
                "adaptive_eco_fps",
                "close_to_tray",
                "start_minimized",
                "edge_glow_follow_cursor",
            ),
        }
        for fname in page_fields.get(page_idx, ()):
            val = getattr(defaults, fname)
            setattr(self.config, fname, list(val) if isinstance(val, list) else val)

        if page_idx == 4 and include_registry:
            set_taskbar_alignment(1)
            set_taskbar_size(0)
            set_taskbar_combine(0)
            set_search_mode(1)
            for adv_k in ("ShowTaskViewButton", "TaskbarBadges", "TaskbarDa", "TaskbarSd"):
                set_advanced_bool(adv_k, True)
            self._native = read_native_settings()
            self.engine.force_rescan()
        elif page_idx == 5:
            self.engine.set_theme_accent_rgb(_palette_accent_rgb(self.config.painting_palette))
            if include_registry and self._native.autostart:
                set_autostart(True, silent_minimized=self.config.start_minimized)

        self._mark_dirty()
        page_names = ("星夜总览", "空间停靠", "动效延时", "材质微光", "Win11 原生", "画境偏好")
        pname = page_names[page_idx] if 0 <= page_idx < len(page_names) else "当前页面"
        self.show_toast(f"已将「{pname}」参数恢复为默认值", "ok")

    def _reset_all_defaults(self) -> None:
        defaults = DockVeilConfig()
        for fname in defaults.__dataclass_fields__:
            val = getattr(defaults, fname)
            setattr(self.config, fname, list(val) if isinstance(val, list) else val)
        self.engine.set_theme_accent_rgb(_palette_accent_rgb(self.config.painting_palette))
        self._mark_dirty()
        self.show_toast("已将全部页面配置恢复为出厂默认值", "ok")

    # --- PAGE 0: Signature Starry Night 2-Column Golden Toggle Matrix ---
    def _page_starlight_matrix(self, snap: EngineSnapshot, w: float) -> None:
        col_gap = 18.0
        cw = (w - col_gap) * 0.5
        start_pos = imgui.get_cursor_screen_pos()

        left_rows: list[tuple[str, str, bool, str]] = [
            ("m_en", "全边缘自动隐藏", self.config.enabled, "开启/暂停左、上、右、下全边缘任务栏自动隐藏"),
            ("m_wa", "释放桌面工作区", self.config.expand_work_area, "隐藏时让最大化窗口铺满全屏不留白边"),
            (
                "m_rd",
                "唤出时窗口避让",
                self.config.reveal_mode == "dodge",
                "开启：任务栏出现时最大化/贴边窗口自动让开位置，继续隐藏后自动恢复全屏原大小；关闭：任务栏直接悬浮覆盖出现，不改变窗口大小",
            ),
            ("m_sd", "智能避让模式", self.config.hide_mode == "smart_dodge", "桌面空闲时常驻，窗口最大化或遮挡边缘时自动隐藏"),
            ("m_as", "开机自动启动", self._native.autostart, "登录 Windows 时以 DockVeil 原生进程与星夜图标自动启动"),
            ("m_fs", "全屏防误触", self.config.fullscreen_guard, "全屏游戏或视频时阻止鼠标贴边误弹出"),
            ("m_pop", "开始菜单保护", self.config.protect_shell_popups, "打开开始菜单/搜索/托盘弹窗时不自动收起"),
            ("m_gl", "晨晖柳絮浮光", self.config.edge_glow_enabled, "鼠标远离时静谧微光，靠近边缘时浮现丁达尔柔晖与随风摇曳的发光柳絮绒团"),
        ]
        right_rows: list[tuple[str, str, bool, str]] = [
            ("r_fl", "悬浮圆角胶囊", self.config.floating_rounded, "将任务栏轻度内收为圆角悬浮胶囊（独立生效，不强制改变材质）"),
            (
                "r_lg",
                "液态玻璃材质",
                self.config.material_mode == "liquid_glass",
                "开启 3D 水滴弯月面透镜折射、微棱镜色散与鼠标追随流光的液态玻璃质感（可单独使用，也可搭配悬浮圆角胶囊）",
            ),
            (
                "r_ac",
                "星夜琉璃材质",
                self.config.material_mode in ("starry", "acrylic"),
                "一键开启任务栏星夜流光/深海亚克力琉璃罩层（与液态玻璃、胶囊模式独立）",
            ),
            ("r_ic", "图标跟随材质", self.config.sync_icons_style, "开启后应用图标与时间随任务栏材质一同渲染光泽；关闭则保持中央图标清透"),
            ("r_tp", "浮窗置顶显示", self.config.gui_always_on_top, "让星夜控制浮窗保持在所有窗口最前"),
            ("r_ec", "失焦智能省电", self.config.adaptive_eco_fps, "控制浮窗失焦闲置时自动降频至 60Hz，收起至托盘时 0% GPU 休眠"),
            ("r_pf", "油画流动与视差", self.config.fx_paint_flow and self.config.fx_parallax, "实时 GLSL 油画笔触微光流动、鼠标漩涡与多层立体视差景深"),
            ("r_mt", "流星与星轨", self.config.fx_shooting_stars and self.config.fx_cursor_trail, "夜空划过暖金流星 + 240Hz 丝滑鼠标星轨彗尾"),
        ]

        row_pitch = 33.8
        for i, (uid, lbl, val, tip) in enumerate(left_rows):
            imgui.set_cursor_screen_pos(imgui.ImVec2(start_pos.x, start_pos.y + i * row_pitch))
            ch, nv = starry_toggle(uid, lbl, val, self._fx, CANVAS_W, CANVAS_H, cw, tip)
            if ch:
                if uid == "m_en":
                    self.config.enabled = nv
                    self.engine.log("自动隐藏引擎已开启" if nv else "自动隐藏引擎已暂停")
                elif uid == "m_wa":
                    self.config.expand_work_area = nv
                elif uid == "m_rd":
                    self.config.reveal_mode = "dodge" if nv else "overlay"
                    self.show_toast(
                        "唤出方式：自动避让出现（隐藏后自动恢复原大小）"
                        if nv
                        else "唤出方式：直接覆盖出现（悬浮不挤压窗口）",
                        "ok",
                    )
                elif uid == "m_sd":
                    self.config.hide_mode = "smart_dodge" if nv else "always"
                elif uid == "m_as":
                    if set_autostart(nv, silent_minimized=self.config.start_minimized):
                        self._native.autostart = nv
                        self.show_toast("已开启开机自动启动 (DockVeil)" if nv else "已关闭开机自动启动", "ok")
                elif uid == "m_fs":
                    self.config.fullscreen_guard = nv
                elif uid == "m_pop":
                    self.config.protect_shell_popups = nv
                elif uid == "m_gl":
                    self.config.edge_glow_enabled = nv
                self._mark_dirty()

        for i, (uid, lbl, val, tip) in enumerate(right_rows):
            imgui.set_cursor_screen_pos(imgui.ImVec2(start_pos.x + cw + col_gap, start_pos.y + i * row_pitch))
            ch, nv = starry_toggle(uid, lbl, val, self._fx, CANVAS_W, CANVAS_H, cw, tip)
            if ch:
                if uid == "r_fl":
                    self.config.floating_rounded = nv
                    if nv and self.config.corner_radius < 8:
                        self.config.corner_radius = 18
                elif uid == "r_lg":
                    self.config.material_mode = "liquid_glass" if nv else "native"
                    self.show_toast(
                        "已开启：液态光学玻璃材质" if nv else "已恢复：系统原生材质", "ok"
                    )
                elif uid == "r_ac":
                    self.config.material_mode = "starry" if nv else "native"
                elif uid == "r_ic":
                    self.config.sync_icons_style = nv
                elif uid == "r_tp":
                    self.config.gui_always_on_top = nv
                elif uid == "r_ec":
                    self.config.adaptive_eco_fps = nv
                elif uid == "r_pf":
                    self.config.fx_paint_flow = nv
                    self.config.fx_parallax = nv
                elif uid == "r_mt":
                    self.config.fx_shooting_stars = nv
                    self.config.fx_cursor_trail = nv
                self._mark_dirty()

        imgui.set_cursor_screen_pos(
            imgui.ImVec2(start_pos.x, start_pos.y + len(left_rows) * row_pitch + 4.0)
        )
        if starry_button("rst_p0", "恢复总览默认开关", w, 28.0, icon_kind="rotate"):
            self._reset_page_defaults(0)

    # --- PAGE 1: 240Hz Celestial Meteor Spatial Stage & Scenario Presets ---
    def _page_spatial_dock(
        self,
        snap: EngineSnapshot,
        w: float,
        t_anim: float,
        dt: float,
        phys_cx: int,
        phys_cy: int,
    ) -> None:
        clicked_edge = draw_starry_spatial_stage(
            snap=snap,
            live_cursor_pos=(phys_cx, phys_cy),
            dt=dt,
            fx=self._fx,
            trigger_zone_px=self.config.trigger_zone_px,
            expand_work_area=self.config.expand_work_area,
            floating_rounded=self.config.floating_rounded,
            edge_glow_enabled=self.config.edge_glow_enabled,
            glow_follow_cursor=self.config.edge_glow_follow_cursor,
            width=w,
            t_now=t_anim,
            on_screen_click=lambda: (
                self.engine.pulse_reveal(2.5),
                self.show_toast("已唤出任务栏 2.5 秒", "info"),
            ),
            reveal_mode=self.config.reveal_mode,
            taskbar_thickness_pct=self.config.taskbar_thickness_pct,
            taskbar_length_pct=self.config.taskbar_length_pct,
            length_inset_px=self.config.length_inset_px,
        )
        if clicked_edge is not None:
            ok = set_taskbar_location(clicked_edge, restart_explorer_now=False)
            self._native = read_native_settings()
            self.engine.force_rescan()
            if ok:
                self.show_toast(
                    f"已设置停靠至{EDGE_LABELS_ZH[clicked_edge]}（若未即时切换可在“原生”页重启资源管理器）",
                    "ok",
                    3.2,
                )

        imgui.spacing()
        ch_p, p_key = starry_pills(
            "presets",
            [(k, PRESETS[k]["name"]) for k in PRESET_ORDER],
            "",
            w,
            height=29.0,
        )
        if ch_p and p_key:
            apply_preset(self.config, p_key)
            self._mark_dirty()
            self.show_toast(
                f"已应用预设：{PRESETS[p_key]['name']} · {PRESETS[p_key]['subtitle']}", "ok", 3.0
            )

        btn_w = (w - 16.0) / 3.0
        if starry_button("reflow_max", "适配最大化窗", btn_w, 30.0, icon_kind="expand"):
            n = self.engine.reflow_maximized_windows()
            self.show_toast(f"已重新适配 {n} 个最大化窗口", "ok")
        imgui.same_line(0.0, 8.0)
        if starry_button("pulse_show", "临时唤出任务栏", btn_w, 30.0, gold=True, icon_kind="eye"):
            self.engine.pulse_reveal(3.0)
            self.show_toast("已唤出任务栏 3 秒", "info")
        imgui.same_line(0.0, 8.0)
        if starry_button("rst_p1", "恢复默认布局", btn_w, 30.0, icon_kind="rotate"):
            self._reset_page_defaults(1)

    # --- PAGE 2: Motion, Timing & Trigger Hotzone ---
    def _page_motion_timing(self, w: float, t_anim: float) -> None:
        ch, mode = starry_pills(
            "hmode",
            [("always", "始终隐藏"), ("smart_dodge", "智能避让"), ("manual", "手动热键")],
            self.config.hide_mode,
            w,
            22.5,
        )
        if ch:
            self.config.hide_mode = mode
            self._mark_dirty()

        ch_rm, rmode = starry_pills(
            "rmode",
            [
                ("overlay", "直接覆盖出现"),
                ("dodge", "自动避让出现"),
            ],
            self.config.reveal_mode,
            w,
            22.5,
            tooltips={
                "overlay": "任务栏直接悬浮覆盖在最大化窗口上方，窗口全程保持铺满不跳动",
                "dodge": "任务栏出现时最大化/贴边窗口自动让开位置，继续隐藏后自动恢复原大小",
            },
        )
        if ch_rm:
            self.config.reveal_mode = rmode
            self._mark_dirty()
            self.show_toast(
                "已设为：自动避让出现（隐藏后自动恢复原大小）"
                if rmode == "dodge"
                else "已设为：直接覆盖出现（悬浮不挤压窗口）",
                "ok",
            )

        ch2, ast = starry_pills(
            "astyle",
            [
                ("hybrid", "幕帘+淡入"),
                ("curtain", "纯幕帘"),
                ("fade", "羽化淡入"),
                ("instant", "瞬时"),
            ],
            self.config.anim_style,
            w,
            22.5,
        )
        if ch2:
            self.config.anim_style = ast
            self._mark_dirty()

        ch3, ease = starry_pills(
            "aease",
            [
                ("expo_out", "Expo"),
                ("cubic_out", "Cubic"),
                ("spring", "弹性"),
                ("linear", "线性"),
            ],
            self.config.anim_easing,
            w,
            22.0,
        )
        if ch3:
            self.config.anim_easing = ease
            self._mark_dirty()

        draw_starry_easing_curve(
            self.config.anim_easing, self.config.anim_duration_ms, w, t_anim, height=40.0
        )

        cw = (w - 14.0) * 0.5
        p0 = imgui.get_cursor_screen_pos()
        c, v = starry_slider_int(
            "tz", "触发边缘厚度", self.config.trigger_zone_px, 2, 24, "%d px", cw, fx=self._fx
        )
        if c:
            self.config.trigger_zone_px = v
            self._mark_dirty()
        c, v = starry_slider_int(
            "sd", "悬停唤出延迟", self.config.show_delay_ms, 0, 500, "%d ms", cw, fx=self._fx
        )
        if c:
            self.config.show_delay_ms = v
            self._mark_dirty()
        c, v = starry_slider_int(
            "ad", "动画时长", self.config.anim_duration_ms, 50, 420, "%d ms", cw, fx=self._fx
        )
        if c:
            self.config.anim_duration_ms = v
            self._mark_dirty()

        rx = p0.x + cw + 14.0
        imgui.set_cursor_screen_pos(imgui.ImVec2(rx, p0.y))
        c, v = starry_slider_int(
            "hd", "离开收起延迟", self.config.hide_delay_ms, 80, 1800, "%d ms", cw, fx=self._fx
        )
        if c:
            self.config.hide_delay_ms = v
            self._mark_dirty()
        imgui.set_cursor_screen_pos(imgui.ImVec2(rx, p0.y + 36.0))
        c, v = starry_slider_int(
            "gr", "悬停宽容边距", self.config.hover_grace_px, 0, 42, "%d px", cw, fx=self._fx
        )
        if c:
            self.config.hover_grace_px = v
            self._mark_dirty()
        imgui.set_cursor_screen_pos(imgui.ImVec2(rx, p0.y + 72.0))
        c, v = starry_toggle(
            "hk_on",
            f"热键 {self._hotkey_label()}",
            self.config.hotkey_enabled,
            self._fx,
            CANVAS_W,
            CANVAS_H,
            cw,
        )
        if c:
            self.config.hotkey_enabled = v
            self._mark_dirty()

        imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x, p0.y + 109.0))
        if starry_button("rst_p2", "恢复动效与延时默认参数", w, 28.0, icon_kind="rotate"):
            self._reset_page_defaults(2)

    # --- PAGE 3: Glass Material, App Icon Style Sync, Capsule Reflow & Progressive Golden Edge ---
    def _page_material_glow(self, w: float) -> None:
        ch, mm = starry_pills(
            "mat",
            [
                ("native", "原生"),
                ("clear", "清透"),
                ("liquid_glass", "液态玻璃"),
                ("acrylic", "亚克力"),
                ("starry", "星夜"),
                ("solid", "自定义"),
            ],
            self.config.material_mode,
            w,
            27.0,
            tooltips={
                "native": "保持 Windows 11 系统原生任务栏材质",
                "clear": "极简半透清透羽化底色",
                "liquid_glass": "3D 水滴弯月面凸透镜曲率折射 + 菲涅尔高光棱 + 微棱镜色散与鼠标追随流光",
                "acrylic": "深海磨砂亚克力质感",
                "starry": "梵高《星夜》松石青与普鲁士蓝流光油画琉璃",
                "solid": "自定义任意 RGBA 着色",
            },
        )
        if ch:
            self.config.material_mode = mm
            self._mark_dirty()

        if self.config.material_mode == "liquid_glass":
            cw_lq = (w - 14.0) * 0.5
            p_lq = imgui.get_cursor_screen_pos()
            c_lr, v_lr = starry_slider_int(
                "liq_ref",
                "透镜折射与色散曲率",
                int(round(self.config.liquid_refraction * 100)),
                35,
                165,
                "%d%%",
                cw_lq,
                fx=self._fx,
            )
            if c_lr:
                self.config.liquid_refraction = round(v_lr / 100.0, 2)
                self._mark_dirty()
            imgui.set_cursor_screen_pos(imgui.ImVec2(p_lq.x + cw_lq + 14.0, p_lq.y))
            c_lf, v_lf = starry_slider_int(
                "liq_fr",
                "玻璃柔焦磨砂度",
                int(round(self.config.liquid_frost * 100)),
                0,
                100,
                "%d%%",
                cw_lq,
                fx=self._fx,
            )
            if c_lf:
                self.config.liquid_frost = round(v_lf / 100.0, 2)
                self._mark_dirty()
        elif self.config.material_mode == "solid":
            imgui.set_next_item_width(w)
            cc, nc = imgui.color_edit4(
                "##mcol",
                self.config.material_color,
                imgui.ColorEditFlags_.alpha_bar | imgui.ColorEditFlags_.no_label,
            )
            if cc:
                self.config.material_color = list(nc)
                self._mark_dirty()

        cw = (w - 14.0) * 0.5
        # App Icon Style Sync & Native Dark Taskbar Base Row!
        p_ic = imgui.get_cursor_screen_pos()
        c, v = starry_toggle(
            "ic_sync",
            "图标跟随材质变色",
            self.config.sync_icons_style,
            self._fx,
            CANVAS_W,
            CANVAS_H,
            cw,
            "开启：任务栏上的应用图标与时间一同融入星夜/亚克力琉璃色调；关闭：中央图标区保留清透原色",
        )
        if c:
            self.config.sync_icons_style = v
            self._mark_dirty()

        imgui.set_cursor_screen_pos(imgui.ImVec2(p_ic.x + cw + 14.0, p_ic.y))
        c, v = starry_toggle(
            "sys_dark_tb",
            "原生深色任务栏底",
            self._native.dark_taskbar_mode,
            self._fx,
            CANVAS_W,
            CANVAS_H,
            cw,
            "将 Win11 任务栏底层切换为深色磨砂底，使亚克力与星夜流光通透度达到最佳效果",
        )
        if c:
            if set_system_dark_taskbar(v):
                self._native.dark_taskbar_mode = v
                self.show_toast("已切换为深色任务栏底色" if v else "已恢复浅色任务栏底色", "ok")

        p_ic2 = imgui.ImVec2(p_ic.x, p_ic.y + 34.5)
        imgui.set_cursor_screen_pos(p_ic2)
        c, v = starry_toggle(
            "cap_rim",
            "胶囊流光金边描边",
            self.config.capsule_rim_glow,
            self._fx,
            CANVAS_W,
            CANVAS_H,
            cw,
            "为悬浮胶囊或非原生材质任务栏外圈绘制柔和发光琉璃描边",
        )
        if c:
            self.config.capsule_rim_glow = v
            self._mark_dirty()

        imgui.set_cursor_screen_pos(imgui.ImVec2(p_ic2.x + cw + 14.0, p_ic2.y))
        c, v = starry_toggle(
            "ic_dim",
            "闲置暗化·悬停点亮",
            self.config.icon_idle_dim,
            self._fx,
            CANVAS_W,
            CANVAS_H,
            cw,
            "鼠标远离时自动柔化降低任务栏与图标亮度，鼠标靠近悬停时丝滑点亮至 100%",
        )
        if c:
            self.config.icon_idle_dim = v
            self._mark_dirty()

        imgui.set_cursor_screen_pos(imgui.ImVec2(p_ic.x, p_ic2.y + 36.0))
        snap_m = self.engine.get_snapshot()
        tb_m = snap_m.taskbars[0] if snap_m.taskbars else None
        vert_m = (tb_m.edge in ("left", "right")) if tb_m else False
        raw_thick_px = (tb_m.tb_box.width if vert_m else tb_m.tb_box.height) if tb_m else 72
        raw_len_px = (tb_m.tb_box.height if vert_m else tb_m.tb_box.width) if tb_m else 1600
        cur_thick_px = max(28, int(round(raw_thick_px * self.config.taskbar_thickness_pct)))
        cur_len_px = max(220, int(round(raw_len_px * self.config.taskbar_length_pct)))
        thick_title = f"任务栏宽度 ({cur_thick_px}px)" if vert_m else f"任务栏高度 ({cur_thick_px}px)"
        len_title = f"任务栏长度 ({cur_len_px}px)"

        p_sz = imgui.get_cursor_screen_pos()
        c_th, v_th = starry_slider_int(
            "tb_th",
            thick_title,
            int(round(self.config.taskbar_thickness_pct * 100)),
            60,
            100,
            "%d%%",
            cw,
            fx=self._fx,
        )
        if c_th:
            self.config.taskbar_thickness_pct = round(v_th / 100.0, 2)
            self._mark_dirty()
        imgui.set_cursor_screen_pos(imgui.ImVec2(p_sz.x + cw + 14.0, p_sz.y))
        c_ln, v_ln = starry_slider_int(
            "tb_ln",
            len_title,
            int(round(self.config.taskbar_length_pct * 100)),
            40,
            100,
            "%d%%",
            cw,
            fx=self._fx,
        )
        if c_ln:
            self.config.taskbar_length_pct = round(v_ln / 100.0, 2)
            self._mark_dirty()

        if self.config.icon_idle_dim:
            p_sl = imgui.get_cursor_screen_pos()
            c_op, v_op = starry_slider_int(
                "opac",
                "整体不透明度",
                int(round(self.config.taskbar_opacity * 100)),
                25,
                100,
                "%d%%",
                cw,
                fx=self._fx,
            )
            if c_op:
                self.config.taskbar_opacity = round(v_op / 100.0, 2)
                self._mark_dirty()
            imgui.set_cursor_screen_pos(imgui.ImVec2(p_sl.x + cw + 14.0, p_sl.y))
            c_id, v_id = starry_slider_int(
                "id_opac",
                "闲置暗化亮度",
                int(round(self.config.icon_idle_opacity * 100)),
                25,
                95,
                "%d%%",
                cw,
                fx=self._fx,
            )
            if c_id:
                self.config.icon_idle_opacity = round(v_id / 100.0, 2)
                self._mark_dirty()
        else:
            c_op, v_op = starry_slider_int(
                "opac",
                "任务栏与图标不透明度",
                int(round(self.config.taskbar_opacity * 100)),
                25,
                100,
                "%d%%",
                w,
                fx=self._fx,
            )
            if c_op:
                self.config.taskbar_opacity = round(v_op / 100.0, 2)
                self._mark_dirty()

        p0 = imgui.get_cursor_screen_pos()
        # Left Column: Clean Independent Floating Capsule
        c, v = starry_toggle(
            "fl_on",
            "悬浮圆角胶囊模式",
            self.config.floating_rounded,
            self._fx,
            CANVAS_W,
            CANVAS_H,
            cw,
            "将任务栏轻度内收为圆角悬浮胶囊（默认仅微缩 24px，不强制开启星夜琉璃材质）",
        )
        if c:
            self.config.floating_rounded = v
            self._mark_dirty()
        c, v = starry_slider_int("crad", "胶囊圆角半径", self.config.corner_radius, 0, 36, "%d px", cw, fx=self._fx)
        if c:
            self.config.corner_radius = v
            self._mark_dirty()
        c, v = starry_slider_int("lins", "胶囊两端微缩", self.config.length_inset_px, 0, 360, "%d px", cw, fx=self._fx)
        if c:
            self.config.length_inset_px = v
            self._mark_dirty()
        c, v = starry_slider_int("egap", "外缘悬浮微缝", self.config.edge_gap_px, 0, 14, "%d px", cw, fx=self._fx)
        if c:
            self.config.edge_gap_px = v
            self._mark_dirty()

        # Right Column: Living Sunlit Willow-Catkin & Tyndall Edge Light
        rx = p0.x + cw + 14.0
        imgui.set_cursor_screen_pos(imgui.ImVec2(rx, p0.y))
        c, v = starry_toggle(
            "gl_on",
            "晨晖柳絮浮光",
            self.config.edge_glow_enabled,
            self._fx,
            CANVAS_W,
            CANVAS_H,
            cw,
            "鼠标靠近屏幕边缘时，浮现温暖柔和的丁达尔光雾与随微风、光标气流轻盈摇曳的发光柳絮绒羽",
        )
        if c:
            self.config.edge_glow_enabled = v
            self._mark_dirty()
        imgui.set_cursor_screen_pos(imgui.ImVec2(rx, p0.y + 35.0))
        c, v = starry_slider_int(
            "gth", "柔晖扩散深度", self.config.edge_glow_thickness, 1, 8, "%d 级", cw, fx=self._fx
        )
        if c:
            self.config.edge_glow_thickness = v
            self._mark_dirty()
        imgui.set_cursor_screen_pos(imgui.ImVec2(rx, p0.y + 71.0))
        c, v = starry_slider_int(
            "glen",
            "柳絮漫游范围",
            int(round(self.config.edge_glow_length_pct * 100)),
            12,
            100,
            "%d%%",
            cw,
            fx=self._fx,
        )
        if c:
            self.config.edge_glow_length_pct = round(v / 100.0, 2)
            self._mark_dirty()
        imgui.set_cursor_screen_pos(imgui.ImVec2(rx, p0.y + 107.0))
        c, v = starry_slider_float(
            "gha", "靠近峰值亮度", self.config.edge_glow_hover_alpha, 0.35, 1.0, "%.2f", cw, fx=self._fx
        )
        if c:
            self.config.edge_glow_hover_alpha = round(v, 2)
            self._mark_dirty()

        imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x, p0.y + 146.0))
        if starry_button("rst_p3", "恢复材质、尺寸与光效默认参数", w, 28.0, icon_kind="rotate"):
            self._reset_page_defaults(3)

    # --- PAGE 4: Native Windows 11 26H2 Taskbar Registry Controls ---
    def _page_native_26h2(self, w: float) -> None:
        now = time.perf_counter()
        if now - self._last_native_poll >= 2.0:
            self._native = read_native_settings()
            self._last_native_poll = now

        cur_edge = LOC_TO_EDGE.get(self._native.location, "bottom")
        ch, ne = starry_pills(
            "nloc",
            [("left", "停靠左侧"), ("top", "停靠顶部"), ("right", "停靠右侧"), ("bottom", "停靠底部")],
            cur_edge,
            w,
            28.0,
        )
        if ch:
            set_taskbar_location(ne, restart_explorer_now=False)
            self._native = read_native_settings()
            self.engine.force_rescan()
            self.show_toast(f"已写入停靠至{EDGE_LABELS_ZH[ne]}（若未生效可点下方重启资源管理器）", "ok", 3.2)

        cw = (w - 12.0) * 0.5
        p0 = imgui.get_cursor_screen_pos()
        ch_a, na = starry_pills(
            "nal", [("0", "靠左/靠顶"), ("1", "居中对齐")], str(self._native.alignment), cw, 26.0
        )
        if ch_a:
            set_taskbar_alignment(int(na))
            self._native = read_native_settings()
            self.show_toast("已更新图标对齐方式", "ok")

        imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x + cw + 12.0, p0.y))
        ch_s, ns = starry_pills(
            "nsz", [("0", "标准图标"), ("1", "紧凑小图标")], str(self._native.size), cw, 26.0
        )
        if ch_s:
            set_taskbar_size(int(ns))
            self._native = read_native_settings()
            self.show_toast("已更新 26H2 任务栏图标尺寸", "ok")

        imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x, p0.y + 34.0))
        snap_n = self.engine.get_snapshot()
        tb_n = snap_n.taskbars[0] if snap_n.taskbars else None
        vert_n = (tb_n.edge in ("left", "right")) if tb_n else (cur_edge in ("left", "right"))
        raw_th_n = (tb_n.tb_box.width if vert_n else tb_n.tb_box.height) if tb_n else 72
        raw_ln_n = (tb_n.tb_box.height if vert_n else tb_n.tb_box.width) if tb_n else 1600
        px_th_n = max(28, int(round(raw_th_n * self.config.taskbar_thickness_pct)))
        px_ln_n = max(220, int(round(raw_ln_n * self.config.taskbar_length_pct)))

        p_dim = imgui.get_cursor_screen_pos()
        c_nth, v_nth = starry_slider_int(
            "ntb_th",
            f"{'任务栏宽度' if vert_n else '任务栏高度'} ({px_th_n}px)",
            int(round(self.config.taskbar_thickness_pct * 100)),
            60,
            100,
            "%d%%",
            cw,
            fx=self._fx,
        )
        if c_nth:
            self.config.taskbar_thickness_pct = round(v_nth / 100.0, 2)
            self._mark_dirty()
        imgui.set_cursor_screen_pos(imgui.ImVec2(p_dim.x + cw + 12.0, p_dim.y))
        c_nln, v_nln = starry_slider_int(
            "ntb_ln",
            f"任务栏长度 ({px_ln_n}px)",
            int(round(self.config.taskbar_length_pct * 100)),
            40,
            100,
            "%d%%",
            cw,
            fx=self._fx,
        )
        if c_nln:
            self.config.taskbar_length_pct = round(v_nln / 100.0, 2)
            self._mark_dirty()

        ch_c, nc = starry_pills(
            "ncmb",
            [("0", "始终合并"), ("1", "满时合并"), ("2", "从不合并")],
            str(self._native.combine_mode),
            w,
            24.0,
        )
        if ch_c:
            set_taskbar_combine(int(nc))
            self._native = read_native_settings()
            self.show_toast("已更新按钮合并规则", "ok")

        ch_sr, nsr = starry_pills(
            "nsrc",
            [("0", "隐藏搜索"), ("1", "搜索图标"), ("2", "搜索框"), ("3", "图标+标签")],
            str(self._native.search_mode),
            w,
            26.0,
        )
        if ch_sr:
            set_search_mode(int(nsr))
            self._native = read_native_settings()
            self.show_toast("已更新搜索栏样式", "ok")

        p1 = imgui.get_cursor_screen_pos()
        elems_l = [
            ("ShowTaskViewButton", "任务视图按钮", self._native.show_task_view),
            ("TaskbarBadges", "应用角标徽章", self._native.show_badges),
        ]
        elems_r = [
            ("TaskbarDa", "小组件入口", self._native.show_widgets),
            ("TaskbarSd", "角落显示桌面", self._native.show_desktop_corner),
        ]
        for i, (k, lbl, val) in enumerate(elems_l):
            imgui.set_cursor_screen_pos(imgui.ImVec2(p1.x, p1.y + i * 34.0))
            c, nv = starry_toggle(f"ne_{k}", lbl, val, self._fx, CANVAS_W, CANVAS_H, cw)
            if c:
                set_advanced_bool(k, nv)
                self._native = read_native_settings()
        for i, (k, lbl, val) in enumerate(elems_r):
            imgui.set_cursor_screen_pos(imgui.ImVec2(p1.x + cw + 12.0, p1.y + i * 34.0))
            c, nv = starry_toggle(f"ne_{k}", lbl, val, self._fx, CANVAS_W, CANVAS_H, cw)
            if c:
                set_advanced_bool(k, nv)
                self._native = read_native_settings()

        imgui.set_cursor_screen_pos(imgui.ImVec2(p1.x, p1.y + 74.0))
        nb_w = (w - 16.0) / 3.0
        if starry_button("rst_p4", "恢复本页默认", nb_w, 30.0, icon_kind="rotate"):
            self._reset_page_defaults(4)
        imgui.same_line(0.0, 8.0)
        if starry_button("rst_exp", "重启资源管理器", nb_w, 30.0, gold=True, icon_kind="rotate"):
            restart_explorer()
            self.engine.force_rescan()
            self.show_toast("正在重启 explorer.exe（托盘与句柄将自动重连）...", "info", 3.0)
        imgui.same_line(0.0, 8.0)
        if starry_button("open_sys", "系统任务栏设置", nb_w, 30.0, icon_kind="gear"):
            open_windows_taskbar_settings()

    # --- PAGE 5: Painting Moods, Tray & Performance Settings ---
    def _page_art_preferences(self, snap: EngineSnapshot, w: float) -> None:
        ch_pal, new_pal = starry_pills(
            "pal_mood",
            [(k, name.split(" · ")[0]) for k, name, _, _ in PALETTES],
            self.config.painting_palette,
            w,
            27.0,
        )
        if ch_pal:
            self.config.painting_palette = new_pal
            self.engine.set_theme_accent_rgb(_palette_accent_rgb(new_pal))
            self._mark_dirty()
            pname = next((n for k, n, _, _ in PALETTES if k == new_pal), new_pal)
            self.show_toast(f"画境色调切换：{pname}", "ok")

        cw = (w - 16.0) * 0.5
        p0 = imgui.get_cursor_screen_pos()
        fx_l = [
            ("fx_ct", "星轨鼠标拖尾", self.config.fx_cursor_trail),
            ("fx_rp", "点击星涟波纹", self.config.fx_click_ripple),
            ("fx_cn", "星尘与星座", self.config.fx_stardust and self.config.fx_constellations),
            ("fx_eco", "失焦智能省电", self.config.adaptive_eco_fps),
        ]
        fx_r = [
            ("app_ct", "关闭时缩入托盘", self.config.close_to_tray),
            ("app_sm", "启动静默驻托盘", self.config.start_minimized),
            ("app_as", "开机自动启动", self._native.autostart),
            ("app_gf", "金边磁吸追随光标", self.config.edge_glow_follow_cursor),
        ]
        for i, (uid, lbl, val) in enumerate(fx_l):
            imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x, p0.y + i * 33.0))
            c, nv = starry_toggle(uid, lbl, val, self._fx, CANVAS_W, CANVAS_H, cw)
            if c:
                if uid == "fx_ct":
                    self.config.fx_cursor_trail = nv
                elif uid == "fx_rp":
                    self.config.fx_click_ripple = nv
                elif uid == "fx_cn":
                    self.config.fx_stardust = nv
                    self.config.fx_constellations = nv
                elif uid == "fx_eco":
                    self.config.adaptive_eco_fps = nv
                self._mark_dirty()

        for i, (uid, lbl, val) in enumerate(fx_r):
            imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x + cw + 16.0, p0.y + i * 33.0))
            c, nv = starry_toggle(uid, lbl, val, self._fx, CANVAS_W, CANVAS_H, cw)
            if c:
                if uid == "app_ct":
                    self.config.close_to_tray = nv
                    self._mark_dirty()
                elif uid == "app_sm":
                    self.config.start_minimized = nv
                    self._mark_dirty()
                    if self._native.autostart:
                        set_autostart(True, silent_minimized=nv)
                elif uid == "app_as":
                    if set_autostart(nv, silent_minimized=self.config.start_minimized):
                        self._native.autostart = nv
                        self.show_toast("已开启开机自启动" if nv else "已关闭开机自启动", "ok")
                elif uid == "app_gf":
                    self.config.edge_glow_follow_cursor = nv
                    self._mark_dirty()

        imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x, p0.y + 136.0))
        if starry_button("mk_desk_lnk", "生成桌面星夜快捷方式", cw, 28.0, gold=True, icon_kind="star"):
            if create_desktop_shortcut():
                self.show_toast("已在桌面生成 DockVeil 星夜图标快捷方式！", "ok")
            else:
                self.show_toast("生成桌面快捷方式失败", "warn")
        imgui.same_line(0.0, 16.0)
        if starry_button("rst_art_def", "恢复默认星夜画境", cw, 28.0, icon_kind="rotate"):
            self._reset_page_defaults(5)

        imgui.set_cursor_screen_pos(imgui.ImVec2(p0.x, p0.y + 170.0))
        if self._font_small is not None:
            imgui.push_font(self._font_small, 13.2)
        dl = imgui.get_window_draw_list()
        lp = imgui.get_cursor_screen_pos()
        dl.add_rect_filled(
            lp, imgui.ImVec2(lp.x + w, lp.y + 44.0), u32(0.02, 0.08, 0.16, 0.52), 10.0
        )
        dl.add_rect(
            lp,
            imgui.ImVec2(lp.x + w, lp.y + 44.0),
            u32(*TEAL_GLOW, 0.22),
            rounding=10.0,
            thickness=1.0,
        )
        imgui.set_cursor_screen_pos(imgui.ImVec2(lp.x + 8.0, lp.y + 4.0))
        if imgui.begin_child("##mini_logs", imgui.ImVec2(w - 16.0, 36.0), 0):
            for line in snap.logs[:8]:
                imgui.text_wrapped(line)
        imgui.end_child()
        if self._font_small is not None:
            imgui.pop_font()

    def _render_toast(self, dl, x: float, y: float, w: float, now: float) -> None:
        if not self._toast_msg or now >= self._toast_until:
            return
        alpha = min(1.0, (self._toast_until - now) / 0.35)
        if self._font_small is not None:
            imgui.push_font(self._font_small, 13.2)
        tsz = imgui.calc_text_size(self._toast_msg)
        bw = min(w, tsz.x + 28.0)
        bh = tsz.y + 12.0
        bx = x + (w - bw) * 0.5
        by = y
        dl.add_rect_filled(
            imgui.ImVec2(bx, by),
            imgui.ImVec2(bx + bw, by + bh),
            u32(0.04, 0.12, 0.22, 0.90 * alpha),
            11.0,
        )
        dl.add_rect(
            imgui.ImVec2(bx, by),
            imgui.ImVec2(bx + bw, by + bh),
            u32(*GOLD_BRIGHT, 0.78 * alpha),
            rounding=11.0,
            thickness=1.1,
        )
        draw_shadow_text(
            dl, imgui.ImVec2(bx + 14.0, by + 6.0), self._toast_msg, u32(*GOLD_BRIGHT, alpha)
        )
        if self._font_small is not None:
            imgui.pop_font()
