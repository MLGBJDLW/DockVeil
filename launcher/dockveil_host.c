#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

/* Minimal dynamic CPython PEP-587 / Stable C-API definitions (no Python.h required) */
typedef void (*fn_Py_SetProgramName)(const wchar_t *);
typedef void (*fn_Py_Initialize)(void);
typedef int  (*fn_PyRun_SimpleString)(const char *);
typedef int  (*fn_Py_FinalizeEx)(void);

static int read_pyvenv_home(const wchar_t *cfg_path, wchar_t *out_home, size_t cap) {
    FILE *f = _wfopen(cfg_path, L"rb");
    if (!f) return 0;
    char line[1024];
    int found = 0;
    while (fgets(line, sizeof(line), f)) {
        if (strncmp(line, "home", 4) == 0) {
            char *eq = strchr(line, '=');
            if (eq) {
                eq++;
                while (*eq == ' ' || *eq == '\t') eq++;
                char *end = eq + strlen(eq);
                while (end > eq && (end[-1] == '\r' || end[-1] == '\n' || end[-1] == ' ')) {
                    *--end = '\0';
                }
                MultiByteToWideChar(CP_UTF8, 0, eq, -1, out_home, (int)cap);
                found = 1;
                break;
            }
        }
    }
    fclose(f);
    return found;
}

int WINAPI wWinMain(HINSTANCE hInst, HINSTANCE hPrev, LPWSTR lpCmdLine, int nShow) {
    (void)hInst; (void)hPrev; (void)lpCmdLine; (void)nShow;

    /* Enable Per-Monitor V2 DPI awareness & explicit Windows 11 AppUserModelID */
    HMODULE hUser32 = GetModuleHandleW(L"user32.dll");
    if (hUser32) {
        typedef BOOL (WINAPI *fn_SetDpiCtx)(HANDLE);
        fn_SetDpiCtx pSetDpi = (fn_SetDpiCtx)(void *)GetProcAddress(hUser32, "SetProcessDpiAwarenessContext");
        if (pSetDpi) pSetDpi((HANDLE)(INT_PTR)-4);
    }
    HMODULE hShell32 = LoadLibraryW(L"shell32.dll");
    if (hShell32) {
        typedef HRESULT (WINAPI *fn_SetAUMID)(PCWSTR);
        fn_SetAUMID pSetId = (fn_SetAUMID)(void *)GetProcAddress(hShell32, "SetCurrentProcessExplicitAppUserModelID");
        if (pSetId) pSetId(L"DockVeil.StarryTaskbarController.v2");
    }

    wchar_t exe_path[MAX_PATH];
    DWORD n = GetModuleFileNameW(NULL, exe_path, MAX_PATH);
    if (n == 0 || n >= MAX_PATH) return 1;

    wchar_t root_dir[MAX_PATH];
    wcscpy_s(root_dir, MAX_PATH, exe_path);
    wchar_t *slash = wcsrchr(root_dir, L'\\');
    if (slash) *slash = L'\0';

    SetCurrentDirectoryW(root_dir);

    wchar_t cfg_path[MAX_PATH];
    swprintf(cfg_path, MAX_PATH, L"%ls\\.venv\\pyvenv.cfg", root_dir);

    wchar_t py_home[MAX_PATH] = {0};
    if (!read_pyvenv_home(cfg_path, py_home, MAX_PATH)) {
        MessageBoxW(NULL, L"未找到 .venv\\pyvenv.cfg 环境配置。", L"DockVeil", MB_ICONERROR);
        return 2;
    }

    SetDllDirectoryW(py_home);

    /* Find python3XX.dll inside py_home */
    wchar_t search_pat[MAX_PATH];
    swprintf(search_pat, MAX_PATH, L"%ls\\python3*.dll", py_home);
    WIN32_FIND_DATAW fd;
    HANDLE hFind = FindFirstFileW(search_pat, &fd);
    wchar_t dll_path[MAX_PATH] = {0};
    if (hFind != INVALID_HANDLE_VALUE) {
        do {
            /* Pick python314.dll (skip python3.dll stub) */
            if (wcslen(fd.cFileName) > wcslen(L"python3.dll")) {
                swprintf(dll_path, MAX_PATH, L"%ls\\%ls", py_home, fd.cFileName);
                break;
            }
        } while (FindNextFileW(hFind, &fd));
        FindClose(hFind);
    }

    if (dll_path[0] == L'\0') {
        MessageBoxW(NULL, L"未找到 Python 核心运行时 DLL。", L"DockVeil", MB_ICONERROR);
        return 3;
    }

    /* Point PYTHONEXECUTABLE at .venv\Scripts\pythonw.exe so CPython activates .venv in-process! */
    wchar_t venv_py[MAX_PATH];
    swprintf(venv_py, MAX_PATH, L"%ls\\.venv\\Scripts\\pythonw.exe", root_dir);
    SetEnvironmentVariableW(L"PYTHONEXECUTABLE", venv_py);
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");

    HMODULE hPy = LoadLibraryExW(dll_path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!hPy) {
        MessageBoxW(NULL, L"加载 python3xx.dll 失败。", L"DockVeil", MB_ICONERROR);
        return 4;
    }

    fn_Py_Initialize pInit = (fn_Py_Initialize)(void *)GetProcAddress(hPy, "Py_Initialize");
    fn_PyRun_SimpleString pRun = (fn_PyRun_SimpleString)(void *)GetProcAddress(hPy, "PyRun_SimpleString");
    fn_Py_FinalizeEx pFin = (fn_Py_FinalizeEx)(void *)GetProcAddress(hPy, "Py_FinalizeEx");
    if (!pInit || !pRun || !pFin) {
        return 5;
    }

    pInit();

    /* Forward command line args, ensure .venv site-packages & root_dir, and execute main.py in-process */
    const char *boot =
        "import os, sys, site, ctypes, runpy\n"
        "root = os.getcwd()\n"
        "if root not in sys.path:\n"
        "    sys.path.insert(0, root)\n"
        "sp = os.path.join(root, '.venv', 'Lib', 'site-packages')\n"
        "if os.path.isdir(sp):\n"
        "    site.addsitedir(sp)\n"
        "# Parse native Win32 command line into sys.argv\n"
        "argc = ctypes.c_int(0)\n"
        "CommandLineToArgvW = ctypes.windll.shell32.CommandLineToArgvW\n"
        "CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]\n"
        "CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)\n"
        "GetCommandLineW = ctypes.windll.kernel32.GetCommandLineW\n"
        "GetCommandLineW.restype = ctypes.c_wchar_p\n"
        "argv_p = CommandLineToArgvW(GetCommandLineW(), ctypes.byref(argc))\n"
        "args = [argv_p[i] for i in range(1, argc.value)] if argv_p else []\n"
        "main_py = os.path.join(root, 'main.py')\n"
        "sys.argv = [main_py] + args\n"
        "if '--test-host-only' in args:\n"
        "    import imgui_bundle\n"
        "    p = os.path.join(root, '.host_ok')\n"
        "    open(p, 'w', encoding='utf-8').write(f'exe={sys.executable}\\npid={os.getpid()}\\nimgui={imgui_bundle.__version__}\\n')\n"
        "else:\n"
        "    try:\n"
        "        runpy.run_path(main_py, run_name='__main__')\n"
        "    except SystemExit:\n"
        "        pass\n";

    pRun(boot);
    pFin();
    return 0;
}
