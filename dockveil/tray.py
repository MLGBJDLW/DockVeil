from __future__ import annotations

import ctypes
import subprocess
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from .win32_api import IMAGE_ICON, LR_LOADFROMFILE, MSG, POINT, kernel32, user32

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_NULL = 0x0000
WM_APP = 0x8000
WM_TRAYICON = WM_APP + 0x24

WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_MBUTTONUP = 0x0208
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIM_SETVERSION = 0x00000004

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

NIIF_USER = 0x00000004
NIIF_NOSOUND = 0x00000010

MF_STRING = 0x00000000
MF_UNCHECKED = 0x00000000
MF_CHECKED = 0x00000008
MF_POPUP = 0x00000010
MF_SEPARATOR = 0x00000800
MFT_RADIOCHECK = 0x00000200

TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
TPM_BOTTOMALIGN = 0x0020

SM_CXSMICON = 49
SM_CYSMICON = 50

# Command IDs
ID_TOGGLE_WIN = 1001
ID_TOGGLE_ENABLE = 1002
ID_TOGGLE_PIN = 1003
ID_PULSE_REVEAL = 1004
ID_TOGGLE_GLOW = 1005
ID_TOGGLE_ROUND = 1006
ID_TOGGLE_TOPMOST = 1007
ID_TOGGLE_AUTOSTART = 1008
ID_CREATE_SHORTCUT = 1009
ID_RESTART_EXPLORER = 1010
ID_EMERGENCY_RESTORE = 1011
ID_QUIT = 1012

ID_MODE_ALWAYS = 1101
ID_MODE_DODGE = 1102
ID_MODE_MANUAL = 1103

ID_REVEAL_OVERLAY = 1151
ID_REVEAL_DODGE = 1152

ID_PRESET_ZEN = 1201
ID_PRESET_SMART = 1202
ID_PRESET_SNAPPY = 1203
ID_PRESET_FLOAT = 1204
ID_PRESET_LIQUID = 1205

ID_MAT_NATIVE = 1301
ID_MAT_CLEAR = 1302
ID_MAT_ACRYLIC = 1303
ID_MAT_STARRY = 1304
ID_MAT_SOLID = 1305
ID_MAT_LIQUID = 1306

ID_LOC_LEFT = 1401
ID_LOC_TOP = 1402
ID_LOC_RIGHT = 1403
ID_LOC_BOTTOM = 1404

WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_byte * 16),
        ("hBalloonIcon", wintypes.HICON),
    ]


shell32 = ctypes.windll.shell32
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL

user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.DestroyMenu.restype = wintypes.BOOL
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL
user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
user32.SetMenuDefaultItem.restype = wintypes.BOOL
user32.CheckMenuRadioItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT, wintypes.UINT, wintypes.UINT]
user32.CheckMenuRadioItem.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [
    wintypes.HMENU,
    wintypes.UINT,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    ctypes.c_void_p,
]
user32.TrackPopupMenu.restype = wintypes.BOOL
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.DestroyIcon.restype = wintypes.BOOL


def _enable_win11_dark_menus() -> None:
    """Enable native Windows 11 rounded dark acrylic popup menus via uxtheme ordinals."""
    try:
        uxtheme = ctypes.WinDLL("uxtheme")
        set_mode = uxtheme[135]
        set_mode.argtypes = [ctypes.c_int]
        set_mode.restype = ctypes.c_int
        flush = uxtheme[136]
        flush.argtypes = []
        flush.restype = None
        set_mode(2)  # ForceDark
        flush()
    except Exception:
        pass


def create_desktop_shortcut() -> bool:
    """Create a DockVeil shortcut on the user's Desktop pointing to native DockVeil.exe."""
    root = Path(__file__).resolve().parent.parent
    native_exe = root / "DockVeil.exe"
    pyw = root / ".venv" / "Scripts" / "pythonw.exe"
    main_py = root / "main.py"
    ico = root / "assets" / "logo.ico"
    if native_exe.exists():
        target = str(native_exe)
        args_line = "$sc.Arguments = ''; "
    else:
        target = str(pyw)
        args_line = f"$sc.Arguments = '\"{main_py}\"'; "
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$desk = [Environment]::GetFolderPath('Desktop'); "
        "$sc = $ws.CreateShortcut((Join-Path $desk 'DockVeil.lnk')); "
        f"$sc.TargetPath = '{target}'; "
        + args_line +
        f"$sc.WorkingDirectory = '{root}'; "
        f"$sc.IconLocation = '{ico},0'; "
        "$sc.Description = 'DockVeil · 星夜浮窗全边缘任务栏控制器'; "
        "$sc.Save()"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=6,
        )
        return res.returncode == 0
    except Exception:
        return False


class TrayController:
    """
    Zero-overhead pure Win32 Shell_NotifyIconW System Tray host with:
      - Native Windows 11 Dark-Mode rounded popup menus & rich submenus
      - Multi-resolution bespoke Starry Night .ico (radiant active & moonlit paused)
      - Left-click instant show/hide toggle & Middle-click instant pause/resume
      - Automatic TaskbarCreated recovery when explorer.exe restarts
      - Silent Starry Night tray notifications
    """

    def __init__(
        self,
        *,
        on_toggle_window: Callable[[], None],
        on_show_window: Callable[[], None],
        on_action: Callable[[int], None],
        get_menu_state: Callable[[], dict],
        on_taskbar_created: Callable[[], None] | None = None,
    ) -> None:
        self._on_toggle_window = on_toggle_window
        self._on_show_window = on_show_window
        self._on_action = on_action
        self._get_menu_state = get_menu_state
        self._on_taskbar_created = on_taskbar_created

        self._hwnd: int = 0
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._hicon_active: int = 0
        self._hicon_paused: int = 0
        self._hicon_balloon: int = 0
        self._wm_taskbar_created: int = 0
        self._last_active: bool | None = None
        self._last_tip: str = ""
        self._wndproc_ref: Any = None
        self._added: bool = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._ready.clear()
        self._thread = threading.Thread(target=self._thread_main, name="DockVeilWin32Tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=1.5)

    def stop(self) -> None:
        hwnd = self._hwnd
        if hwnd:
            try:
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def sync_state(self, active: bool, edge_label: str, window_hidden: bool) -> None:
        if not self._hwnd or not self._added:
            return
        status = "自动隐藏托管中" if active else "已暂停"
        win_hint = "单击唤出星夜面板" if window_hidden else "单击收起面板至托盘"
        tip = f"DockVeil · {edge_label}{status}\n{win_hint} · 中键暂停"
        if active == self._last_active and tip == self._last_tip:
            return
        self._last_active = active
        self._last_tip = tip

        nid = self._make_nid(NIF_ICON | NIF_TIP)
        nid.hIcon = self._hicon_active if active else (self._hicon_paused or self._hicon_active)
        nid.szTip = tip[:127]
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def notify(self, title: str, message: str) -> None:
        if not self._hwnd or not self._added:
            return
        nid = self._make_nid(NIF_INFO)
        nid.szInfoTitle = title[:63]
        nid.szInfo = message[:255]
        nid.dwInfoFlags = NIIF_USER | NIIF_NOSOUND
        nid.hBalloonIcon = self._hicon_balloon or self._hicon_active
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    # --- Internal Win32 Message Thread ---
    def _make_nid(self, flags: int) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self._hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAYICON
        return nid

    def _load_icons(self) -> None:
        assets = Path(__file__).resolve().parent.parent / "assets"
        ico_act = assets / "logo.ico"
        ico_pau = assets / "logo_paused.ico"
        cx = max(16, int(user32.GetSystemMetrics(SM_CXSMICON)))
        cy = max(16, int(user32.GetSystemMetrics(SM_CYSMICON)))
        if ico_act.exists():
            self._hicon_active = int(
                user32.LoadImageW(None, str(ico_act), IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
            )
            self._hicon_balloon = int(
                user32.LoadImageW(None, str(ico_act), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            )
        if ico_pau.exists():
            self._hicon_paused = int(
                user32.LoadImageW(None, str(ico_pau), IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
            )

    def _register_tray_icon(self) -> None:
        st = self._get_menu_state()
        active = bool(st.get("enabled", True))
        nid = self._make_nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        nid.hIcon = self._hicon_active if active else (self._hicon_paused or self._hicon_active)
        nid.szTip = "DockVeil · 星夜浮窗全边缘任务栏控制器"
        self._added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
        self._last_active = None  # Force next sync_state refresh

    def _remove_tray_icon(self) -> None:
        if self._hwnd and self._added:
            nid = self._make_nid(0)
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            self._added = False

    def _show_context_menu(self) -> None:
        st = self._get_menu_state()
        menu = user32.CreatePopupMenu()
        if not menu:
            return

        sub_mode = user32.CreatePopupMenu()
        sub_reveal = user32.CreatePopupMenu()
        sub_preset = user32.CreatePopupMenu()
        sub_mat = user32.CreatePopupMenu()
        sub_loc = user32.CreatePopupMenu()

        try:
            win_hidden = bool(st.get("window_hidden", False))
            top_lbl = "✦ 唤出 DockVeil 星夜面板" if win_hidden else "✦ 收起星夜面板至托盘"
            user32.AppendMenuW(menu, MF_STRING, ID_TOGGLE_WIN, top_lbl)
            user32.SetMenuDefaultItem(menu, ID_TOGGLE_WIN, 0)
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

            en_flag = MF_CHECKED if st.get("enabled") else MF_UNCHECKED
            pin_flag = MF_CHECKED if st.get("pinned") else MF_UNCHECKED
            hk = st.get("hotkey_label", "Ctrl+Alt+T")
            user32.AppendMenuW(menu, MF_STRING | en_flag, ID_TOGGLE_ENABLE, "启用全边缘自动隐藏")
            user32.AppendMenuW(menu, MF_STRING | pin_flag, ID_TOGGLE_PIN, f"临时锁定展开任务栏 ({hk})")
            user32.AppendMenuW(menu, MF_STRING, ID_PULSE_REVEAL, "临时唤出任务栏 (3秒)")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

            # Submenu 1: Hide Strategy
            user32.AppendMenuW(sub_mode, MF_STRING, ID_MODE_ALWAYS, "始终自动隐藏")
            user32.AppendMenuW(sub_mode, MF_STRING, ID_MODE_DODGE, "智能避让 (窗口最大化/遮挡)")
            user32.AppendMenuW(sub_mode, MF_STRING, ID_MODE_MANUAL, "仅手动 / 热键呼出")
            cur_mode = st.get("hide_mode", "always")
            mode_id = {"always": ID_MODE_ALWAYS, "smart_dodge": ID_MODE_DODGE, "manual": ID_MODE_MANUAL}.get(
                cur_mode, ID_MODE_ALWAYS
            )
            user32.CheckMenuRadioItem(sub_mode, ID_MODE_ALWAYS, ID_MODE_MANUAL, mode_id, MFT_RADIOCHECK)
            user32.AppendMenuW(menu, MF_POPUP, int(sub_mode), "隐藏策略")

            # Submenu 1b: Reveal Window Behavior (Overlay vs Dodge)
            user32.AppendMenuW(sub_reveal, MF_STRING, ID_REVEAL_OVERLAY, "直接覆盖出现 (悬浮于最大化窗口之上)")
            user32.AppendMenuW(sub_reveal, MF_STRING, ID_REVEAL_DODGE, "自动避让出现 (窗口让位 · 隐藏后恢复原大小)")
            rev_id = ID_REVEAL_DODGE if st.get("reveal_mode", "overlay") == "dodge" else ID_REVEAL_OVERLAY
            user32.CheckMenuRadioItem(sub_reveal, ID_REVEAL_OVERLAY, ID_REVEAL_DODGE, rev_id, MFT_RADIOCHECK)
            user32.AppendMenuW(menu, MF_POPUP, int(sub_reveal), "唤出展现方式")

            # Submenu 2: Quick Scenario Presets
            user32.AppendMenuW(sub_preset, MF_STRING, ID_PRESET_ZEN, "沉浸专注 · 幕帘滑出+柳絮微光")
            user32.AppendMenuW(sub_preset, MF_STRING, ID_PRESET_LIQUID, "液态玻璃 · 水滴透镜折射+微缩胶囊")
            user32.AppendMenuW(sub_preset, MF_STRING, ID_PRESET_SMART, "智能避让 · 空闲常驻+亚克力")
            user32.AppendMenuW(sub_preset, MF_STRING, ID_PRESET_SNAPPY, "极客瞬显 · 零延迟极速响应")
            user32.AppendMenuW(sub_preset, MF_STRING, ID_PRESET_FLOAT, "悬浮琉璃 · 星夜油画胶囊")
            user32.AppendMenuW(menu, MF_POPUP, int(sub_preset), "一键场景预设")

            # Submenu 3: Taskbar Glass Material
            user32.AppendMenuW(sub_mat, MF_STRING, ID_MAT_NATIVE, "系统原生 (Native)")
            user32.AppendMenuW(sub_mat, MF_STRING, ID_MAT_CLEAR, "清透羽化 (Clear)")
            user32.AppendMenuW(sub_mat, MF_STRING, ID_MAT_LIQUID, "液态光学玻璃 (Liquid Glass)")
            user32.AppendMenuW(sub_mat, MF_STRING, ID_MAT_ACRYLIC, "深海磨砂亚克力 (Acrylic)")
            user32.AppendMenuW(sub_mat, MF_STRING, ID_MAT_STARRY, "星夜流光琉璃 (Starry)")
            user32.AppendMenuW(sub_mat, MF_STRING, ID_MAT_SOLID, "自定义霓虹着色 (Custom)")
            mat_id = {
                "native": ID_MAT_NATIVE,
                "clear": ID_MAT_CLEAR,
                "liquid_glass": ID_MAT_LIQUID,
                "acrylic": ID_MAT_ACRYLIC,
                "starry": ID_MAT_STARRY,
                "blur": ID_MAT_STARRY,
                "solid": ID_MAT_SOLID,
            }.get(st.get("material_mode", "native"), ID_MAT_NATIVE)
            user32.CheckMenuRadioItem(sub_mat, ID_MAT_NATIVE, ID_MAT_LIQUID, mat_id, MFT_RADIOCHECK)
            user32.AppendMenuW(menu, MF_POPUP, int(sub_mat), "任务栏玻璃材质")

            # Submenu 4: Win11 26H2 Dock Position
            user32.AppendMenuW(sub_loc, MF_STRING, ID_LOC_LEFT, "停靠屏幕左侧")
            user32.AppendMenuW(sub_loc, MF_STRING, ID_LOC_TOP, "停靠屏幕顶部")
            user32.AppendMenuW(sub_loc, MF_STRING, ID_LOC_RIGHT, "停靠屏幕右侧")
            user32.AppendMenuW(sub_loc, MF_STRING, ID_LOC_BOTTOM, "停靠屏幕底部")
            loc_id = {
                "left": ID_LOC_LEFT,
                "top": ID_LOC_TOP,
                "right": ID_LOC_RIGHT,
                "bottom": ID_LOC_BOTTOM,
            }.get(st.get("edge", "bottom"), ID_LOC_BOTTOM)
            user32.CheckMenuRadioItem(sub_loc, ID_LOC_LEFT, ID_LOC_BOTTOM, loc_id, MFT_RADIOCHECK)
            user32.AppendMenuW(menu, MF_POPUP, int(sub_loc), "停靠位置 (Win11 26H2)")

            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(
                menu,
                MF_STRING | (MF_CHECKED if st.get("edge_glow") else MF_UNCHECKED),
                ID_TOGGLE_GLOW,
                "边缘晨晖柳絮浮光",
            )
            user32.AppendMenuW(
                menu,
                MF_STRING | (MF_CHECKED if st.get("floating_rounded") else MF_UNCHECKED),
                ID_TOGGLE_ROUND,
                "悬浮圆角胶囊裁剪",
            )
            user32.AppendMenuW(
                menu,
                MF_STRING | (MF_CHECKED if st.get("always_on_top") else MF_UNCHECKED),
                ID_TOGGLE_TOPMOST,
                "星夜浮窗置顶显示",
            )
            user32.AppendMenuW(
                menu,
                MF_STRING | (MF_CHECKED if st.get("autostart") else MF_UNCHECKED),
                ID_TOGGLE_AUTOSTART,
                "开机自动启动",
            )
            user32.AppendMenuW(menu, MF_STRING, ID_CREATE_SHORTCUT, "生成桌面星夜快捷方式")

            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, ID_RESTART_EXPLORER, "安全重启资源管理器 (explorer.exe)")
            user32.AppendMenuW(menu, MF_STRING, ID_EMERGENCY_RESTORE, "紧急还原：立即显示任务栏并恢复工作区")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "退出 DockVeil（自动还原任务栏）")

            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self._hwnd)
            cmd = int(
                user32.TrackPopupMenu(
                    menu,
                    TPM_RIGHTBUTTON | TPM_BOTTOMALIGN | TPM_NONOTIFY | TPM_RETURNCMD,
                    pt.x,
                    pt.y,
                    0,
                    self._hwnd,
                    None,
                )
            )
            user32.PostMessageW(self._hwnd, WM_NULL, 0, 0)
            if cmd > 0:
                if cmd == ID_TOGGLE_WIN:
                    self._on_toggle_window()
                else:
                    self._on_action(cmd)
        finally:
            # Destroying parent menu automatically destroys attached popup submenus
            user32.DestroyMenu(menu)

    def _thread_main(self) -> None:
        _enable_win11_dark_menus()
        self._load_icons()
        self._wm_taskbar_created = int(user32.RegisterWindowMessageW("TaskbarCreated"))
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = "DockVeilNativeTrayHost_v2"

        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                ev = int(lparam) & 0xFFFF
                if ev == WM_LBUTTONUP:
                    self._on_toggle_window()
                    return 0
                if ev == WM_LBUTTONDBLCLK:
                    self._on_show_window()
                    return 0
                if ev == WM_MBUTTONUP:
                    self._on_action(ID_TOGGLE_ENABLE)
                    return 0
                if ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_context_menu()
                    return 0
            elif self._wm_taskbar_created and msg == self._wm_taskbar_created:
                # explorer.exe restarted -> immediately re-add our Starry Night tray icon!
                self._register_tray_icon()
                if self._on_taskbar_created:
                    self._on_taskbar_created()
                return 0
            elif msg == WM_CLOSE:
                self._remove_tray_icon()
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                self._remove_tray_icon()
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wnd_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self._hwnd = int(
            user32.CreateWindowExW(
                0, cls_name, "DockVeilTrayHost", 0, 0, 0, 0, 0, None, None, hinst, None
            )
        )
        if self._hwnd:
            self._register_tray_icon()
        self._ready.set()

        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        for hic in (self._hicon_active, self._hicon_paused, self._hicon_balloon):
            if hic:
                try:
                    user32.DestroyIcon(hic)
                except Exception:
                    pass
        self._hwnd = 0
