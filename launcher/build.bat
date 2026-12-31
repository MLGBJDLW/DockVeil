@echo off
setlocal
cd /d "%~dp0"
echo [DockVeil] Compiling native Windows host DockVeil.exe...
windres -c 65001 dockveil.rc -O coff -o dockveil_res.o
if errorlevel 1 (
    echo [ERROR] windres failed. Ensure MinGW-w64 is installed and on PATH.
    exit /b 1
)
gcc -O2 -s -Wall -Wextra -municode -mwindows dockveil_host.c dockveil_res.o -lshell32 -o "..\DockVeil.exe"
if errorlevel 1 (
    echo [ERROR] gcc failed.
    exit /b 1
)
del /f /q dockveil_res.o >nul 2>&1
echo [DockVeil] Build succeeded: ..\DockVeil.exe
endlocal
