@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==========================================
echo   DropSort - First-Time Setup ^& Launcher
echo ==========================================
echo.

set "NEED_VENV=0"
if not exist ".venv\Scripts\pythonw.exe" (
    set "NEED_VENV=1"
) else (
    ".venv\Scripts\python.exe" -c "import PySide6, watchdog, pypdf, PIL" >nul 2>&1
    if errorlevel 1 (
        echo Existing .venv is incomplete or incompatible. Rebuilding...
        rmdir /s /q .venv >nul 2>&1
        set "NEED_VENV=1"
    )
)

if not "!NEED_VENV!"=="1" goto :after_venv

set "PY_CMD="
for %%V in (3.12 3.11 3.13 3.10 3.9) do (
    if "!PY_CMD!"=="" (
        py -%%V -c "import sys" >nul 2>&1 && set "PY_CMD=py -%%V"
    )
)
if "!PY_CMD!"=="" (
    where py >nul 2>&1 && set "PY_CMD=py -3"
)
if "!PY_CMD!"=="" (
    where python >nul 2>&1 && set "PY_CMD=python"
)
if "!PY_CMD!"=="" (
    echo Python 3.10-3.13 was not found on your system.
    echo Please install Python 3.12 from https://www.python.org/downloads/windows/
    echo Make sure to check "Add python.exe to PATH" during installation.
    pause
    exit /b 1
)

set "PY_MAJ=0"
set "PY_MIN=0"
for /f "tokens=2 delims= " %%V in ('!PY_CMD! --version 2^>^&1') do (
    for /f "tokens=1,2 delims=." %%A in ("%%V") do (
        set "PY_MAJ=%%A"
        set "PY_MIN=%%B"
    )
)
if !PY_MAJ! EQU 3 if !PY_MIN! GEQ 15 (
    echo Detected Python !PY_MAJ!.!PY_MIN!, which is too new for PySide6 prebuilt wheels.
    echo Please install Python 3.12 or 3.11 from https://www.python.org/downloads/windows/
    echo Then re-run Setup DropSort.bat.
    pause
    exit /b 1
)

echo [1/3] Creating virtual environment with !PY_CMD!...
!PY_CMD! -m venv .venv
if errorlevel 1 (
    echo Failed to create virtual environment.
    pause
    exit /b 1
)

echo [2/3] Installing DropSort dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\pip.exe" install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Failed to install dependencies.
    echo If you are behind a proxy or offline, check your internet connection.
    echo Otherwise install Python 3.12 from https://www.python.org/downloads/windows/
    rmdir /s /q .venv >nul 2>&1
    pause
    exit /b 1
)

:after_venv

echo [3/3] Creating Desktop shortcut...
set "SHORTCUT_VBS=%TEMP%\dropsort_shortcut_%RANDOM%.vbs"
> "%SHORTCUT_VBS%" echo Set ws = CreateObject("WScript.Shell")
>> "%SHORTCUT_VBS%" echo Set fso = CreateObject("Scripting.FileSystemObject")
>> "%SHORTCUT_VBS%" echo rootDir = fso.GetAbsolutePathName(WScript.Arguments(0))
>> "%SHORTCUT_VBS%" echo desktopDir = ws.SpecialFolders("Desktop")
>> "%SHORTCUT_VBS%" echo Set sc = ws.CreateShortcut(desktopDir ^& "\DropSort.lnk")
>> "%SHORTCUT_VBS%" echo sc.TargetPath = rootDir ^& "\Launch DropSort.vbs"
>> "%SHORTCUT_VBS%" echo sc.WorkingDirectory = rootDir
>> "%SHORTCUT_VBS%" echo sc.IconLocation = rootDir ^& "\dropsort\ui\dropsort_icon.ico,0"
>> "%SHORTCUT_VBS%" echo sc.Description = "DropSort - Smart Downloads Organizer"
>> "%SHORTCUT_VBS%" echo sc.Save
cscript //nologo "%SHORTCUT_VBS%" "%~dp0."
if errorlevel 1 (
    echo Warning: Could not create Desktop shortcut automatically.
    echo Right-click "Launch DropSort.vbs" -^> Send to -^> Desktop ^(create shortcut^).
)
del /q "%SHORTCUT_VBS%" >nul 2>&1

echo Launching DropSort...
start "" wscript.exe "%~dp0Launch DropSort.vbs"
exit /b 0
