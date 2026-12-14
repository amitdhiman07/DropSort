@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==========================================
echo   DropSort - First-Time Setup ^& Launcher
echo ==========================================
echo.

if not exist ".venv\Scripts\pythonw.exe" (
    set "PY_CMD="
    where py >nul 2>&1 && set "PY_CMD=py -3"
    if "!PY_CMD!"=="" (
        where python >nul 2>&1 && set "PY_CMD=python"
    )
    if "!PY_CMD!"=="" (
        echo Python 3.9+ was not found on your system.
        echo Please install Python from https://www.python.org/downloads/
        echo Make sure to check "Add Python to PATH" during installation.
        pause
        exit /b 1
    )

    echo [1/3] Creating virtual environment...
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
        echo Failed to install dependencies. Check your internet connection and try again.
        pause
        exit /b 1
    )
)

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
