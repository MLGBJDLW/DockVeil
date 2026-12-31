from __future__ import annotations

import argparse
import atexit
import ctypes
import signal
from ctypes import wintypes

from dockveil import __app_name__
from dockveil.config import CONFIG_PATH, DockVeilConfig
from dockveil.ui import DockVeilApp
from dockveil.win32_api import (
    SW_RESTORE,
    SW_SHOW,
    enable_per_monitor_dpi,
    kernel32,
    set_app_user_model_id,
    user32,
)

ERROR_ALREADY_EXISTS = 183


def _acquire_single_instance() -> int:
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, "Local\\DockVeil_SingleInstance_Mutex_v1")
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        existing = user32.FindWindowW(None, __app_name__)
        if existing:
            user32.ShowWindow(existing, SW_SHOW)
            user32.ShowWindow(existing, SW_RESTORE)
            user32.SetForegroundWindow(existing)
        if handle:
            kernel32.CloseHandle(handle)
        return 0
    return int(handle)


def main() -> int:
    enable_per_monitor_dpi()
    set_app_user_model_id("DockVeil.StarryTaskbarController.v2")

    parser = argparse.ArgumentParser(description="DockVeil — Starry Night Win11 All-Edge Taskbar Customizer")
    parser.add_argument("--minimized", action="store_true", help="启动时静默最小化到系统托盘")
    args = parser.parse_args()

    mutex = _acquire_single_instance()
    if not mutex:
        return 0

    cfg = DockVeilConfig.load(CONFIG_PATH)
    app = DockVeilApp(cfg, start_minimized=args.minimized)

    def _safe_cleanup() -> None:
        try:
            app.tray.stop()
        except Exception:
            pass
        try:
            app.engine.stop()
        except Exception:
            pass
        try:
            kernel32.CloseHandle(mutex)
        except Exception:
            pass

    atexit.register(_safe_cleanup)

    def _sig_handler(_signum, _frame) -> None:
        app.request_quit()

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    try:
        app.run()
    finally:
        _safe_cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
