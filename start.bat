@echo off
cd /d "%~dp0"
if exist "%~dp0DockVeil.exe" (
    start "" "%~dp0DockVeil.exe" %*
) else (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0main.py" %*
)
