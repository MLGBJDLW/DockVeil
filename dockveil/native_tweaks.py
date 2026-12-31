from __future__ import annotations

import os
import subprocess
import sys
import winreg
from dataclasses import dataclass
from pathlib import Path

from .win32_api import broadcast_setting_change

ADV_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
SEARCH_KEY = r"Software\Microsoft\Windows\CurrentVersion\Search"
PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_RUN_NAME = "DockVeil"

# Win11 26H2 TaskbarLocation mapping: 0=Left, 1=Top, 2=Right, 3=Bottom
EDGE_TO_LOC = {"left": 0, "top": 1, "right": 2, "bottom": 3}
LOC_TO_EDGE = {0: "left", 1: "top", 2: "right", 3: "bottom"}


def _read_dword(root, subkey: str, name: str, default: int) -> int:
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as k:
            val, reg_type = winreg.QueryValueEx(k, name)
            if reg_type == winreg.REG_DWORD:
                return int(val)
    except OSError:
        pass
    return default


def _write_dword(root, subkey: str, name: str, value: int) -> bool:
    try:
        with winreg.CreateKeyEx(root, subkey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(value))
        return True
    except OSError:
        return False


@dataclass
class NativeTaskbarSettings:
    location: int = 3          # 0=Left, 1=Top, 2=Right, 3=Bottom
    alignment: int = 1         # 0=Left, 1=Center
    size: int = 0              # 0=Default, 1=Small (Win11 26H2)
    small_icons: int = 0       # 0=When full / default, 1=Always (legacy/26H2)
    combine_mode: int = 0      # 0=Always, 1=When full, 2=Never
    search_mode: int = 2       # 0=Hide, 1=Icon, 2=Box, 3=Icon+Label
    show_task_view: bool = True
    show_widgets: bool = True
    show_badges: bool = True
    show_flashing: bool = True
    show_desktop_corner: bool = True
    dark_taskbar_mode: bool = True
    transparency_enabled: bool = True
    autostart: bool = False


def read_native_settings() -> NativeTaskbarSettings:
    sys_light = _read_dword(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY, "SystemUsesLightTheme", 0)
    transp = _read_dword(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY, "EnableTransparency", 1)
    return NativeTaskbarSettings(
        location=_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarLocation", 3),
        alignment=_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarAl", 1),
        size=(
            1
            if (
                _read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarSize", 0) == 1
                or _read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarSmallIcons", 0) == 1
            )
            else 0
        ),
        small_icons=_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarSmallIcons", 0),
        combine_mode=_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarGlomLevel", 0),
        search_mode=_read_dword(winreg.HKEY_CURRENT_USER, SEARCH_KEY, "SearchboxTaskbarMode", 2),
        show_task_view=bool(
            _read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "ShowTaskViewButton", 1)
        ),
        show_widgets=bool(_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarDa", 1)),
        show_badges=bool(_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarBadges", 1)),
        show_flashing=bool(_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarFlashing", 1)),
        show_desktop_corner=bool(_read_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarSd", 1)),
        dark_taskbar_mode=(sys_light == 0),
        transparency_enabled=bool(transp),
        autostart=is_autostart_enabled(),
    )


def set_system_dark_taskbar(dark: bool) -> bool:
    ok1 = _write_dword(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY, "SystemUsesLightTheme", 0 if dark else 1)
    _write_dword(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY, "EnableTransparency", 1)
    if ok1:
        broadcast_setting_change("ImmersiveColorSet")
    return ok1


def set_taskbar_location(edge: str, restart_explorer_now: bool = False) -> bool:
    loc = EDGE_TO_LOC.get(edge, 3)
    ok = _write_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarLocation", loc)
    if ok:
        broadcast_setting_change("TraySettings")
        if restart_explorer_now:
            restart_explorer()
    return ok


def set_taskbar_alignment(align: int) -> bool:
    ok = _write_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarAl", align)
    if ok:
        broadcast_setting_change("TraySettings")
    return ok


def set_taskbar_size(size: int) -> bool:
    val = 1 if int(size) else 0
    ok1 = _write_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarSize", val)
    ok2 = _write_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarSmallIcons", val)
    if ok1 or ok2:
        broadcast_setting_change("TraySettings")
    return ok1 or ok2


def set_taskbar_combine(mode: int) -> bool:
    ok = _write_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, "TaskbarGlomLevel", mode)
    if ok:
        broadcast_setting_change("TraySettings")
    return ok


def set_search_mode(mode: int) -> bool:
    ok = _write_dword(winreg.HKEY_CURRENT_USER, SEARCH_KEY, "SearchboxTaskbarMode", mode)
    if ok:
        broadcast_setting_change("TraySettings")
    return ok


def set_advanced_bool(name: str, enabled: bool) -> bool:
    ok = _write_dword(winreg.HKEY_CURRENT_USER, ADV_KEY, name, 1 if enabled else 0)
    if ok:
        broadcast_setting_change("TraySettings")
    return ok


def open_windows_taskbar_settings() -> None:
    try:
        os.startfile("ms-settings:taskbar")
    except Exception:
        pass


def restart_explorer() -> None:
    """Safely restart explorer.exe so stubborn taskbar registry changes take effect."""
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "explorer.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        )
    except Exception:
        pass
    try:
        subprocess.Popen(
            ["explorer.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception:
        pass


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, APP_RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool, silent_minimized: bool = True) -> bool:
    root_dir = Path(__file__).resolve().parent.parent
    native_exe = root_dir / "DockVeil.exe"
    arg_flag = " --minimized" if silent_minimized else ""
    if native_exe.exists():
        cmd = f'"{native_exe}"{arg_flag}'
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        exe = str(pythonw if pythonw.exists() else Path(sys.executable))
        main_py = str(root_dir / "main.py")
        cmd = f'"{exe}" "{main_py}"{arg_flag}'
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, APP_RUN_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, APP_RUN_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
