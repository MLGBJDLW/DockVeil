$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "=== DockVeil Environment Setup ===" -ForegroundColor Cyan

# 1. Locate Python 3.11+
$pyCmd = $null
foreach ($cand in @("py", "python", "python3")) {
    if (Get-Command $cand -ErrorAction SilentlyContinue) {
        $pyCmd = $cand
        break
    }
}
if (-not $pyCmd) {
    Write-Error "Python 3.11+ not found on PATH. Please install Python 3 from https://www.python.org/downloads/ and re-run setup."
    exit 1
}

# 2. Create .venv if missing
$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "[1/4] Creating Python virtual environment (.venv)..." -ForegroundColor Yellow
    if ($pyCmd -eq "py") {
        & py -3 -m venv ".venv"
    } else {
        & $pyCmd -m venv ".venv"
    }
} else {
    Write-Host "[1/4] Using existing .venv." -ForegroundColor Green
}

# 3. Install dependencies
Write-Host "[2/4] Installing Python dependencies from requirements.txt..." -ForegroundColor Yellow
& $venvPy -m pip install --upgrade pip --quiet
& $venvPy -m pip install -r (Join-Path $Root "requirements.txt")

# 4. Build native DockVeil.exe if missing and MinGW-w64 is available
$exePath = Join-Path $Root "DockVeil.exe"
if (-not (Test-Path $exePath)) {
    if ((Get-Command gcc -ErrorAction SilentlyContinue) -and (Get-Command windres -ErrorAction SilentlyContinue)) {
        Write-Host "[3/4] Compiling native DockVeil.exe via MinGW-w64..." -ForegroundColor Yellow
        Push-Location (Join-Path $Root "launcher")
        try {
            & windres -c 65001 dockveil.rc -O coff -o dockveil_res.o
            & gcc -O2 -s -Wall -Wextra -municode -mwindows dockveil_host.c dockveil_res.o -lshell32 -o $exePath
            Remove-Item -Force -ErrorAction SilentlyContinue dockveil_res.o
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[3/4] DockVeil.exe not present and MinGW-w64 not found." -ForegroundColor DarkYellow
        Write-Host "      You can download DockVeil.exe from GitHub Releases or launch directly with launch.vbs." -ForegroundColor DarkYellow
    }
} else {
    Write-Host "[3/4] Native DockVeil.exe ready." -ForegroundColor Green
}

# 5. Create local shortcut DockVeil.lnk with Starry Night icon
Write-Host "[4/4] Creating DockVeil.lnk shortcut..." -ForegroundColor Yellow
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path $Root "DockVeil.lnk"))
$icoPath = Join-Path $Root "assets\logo.ico"
if (Test-Path $exePath) {
    $lnk.TargetPath = $exePath
    $lnk.Arguments = ""
    $lnk.IconLocation = "$exePath,0"
} else {
    $lnk.TargetPath = Join-Path $Root ".venv\Scripts\pythonw.exe"
    $lnk.Arguments = "`"$(Join-Path $Root 'main.py')`""
    if (Test-Path $icoPath) { $lnk.IconLocation = $icoPath }
}
$lnk.WorkingDirectory = $Root
$lnk.Description = "DockVeil - Windows 11 Starry Night Taskbar Controller"
$lnk.Save()

Write-Host ""
Write-Host "Setup complete! Double-click DockVeil.lnk or DockVeil.exe (or launch.vbs) to start." -ForegroundColor Green
