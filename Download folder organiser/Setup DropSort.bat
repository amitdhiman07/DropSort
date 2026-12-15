@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ==========================================
echo   DropSort - First-Time Setup ^& Launcher
echo ==========================================
echo.

if not exist ".venv\.consent_accepted" (
    echo ------------------------------------------------------------
    echo  PRIVACY ^& LOCAL DATA DISCLAIMER
    echo ------------------------------------------------------------
    echo  DropSort runs 100%% locally on your computer.
    echo  All file sorting, PDF/OCR analysis, history, and optional
    echo  local AI stay strictly on your device -- no files or user
    echo  data are ever uploaded or shared with external servers.
    echo ------------------------------------------------------------
    echo.
    set "CONSENT="
    set /p "CONSENT=Do you understand and consent to proceed with local setup? (Y/N): "
    if /i not "!CONSENT!"=="Y" if /i not "!CONSENT!"=="YES" (
        echo.
        echo Setup cancelled because consent was not provided.
        pause
        exit /b 1
    )
    echo.
)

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

set "PY_EXE="
set "PY_ARG="
call :find_python

if "!PY_EXE!"=="" (
    echo Compatible Python ^(3.9-3.14^) was not found.
    echo [0/3] Installing Python 3.12.10 automatically...
    where winget >nul 2>&1
    if not errorlevel 1 (
        winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
        call :find_python
    )
)

if "!PY_EXE!"=="" (
    echo Downloading official Python 3.12.10 installer...
    set "PY_URL=https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
    if /i "%PROCESSOR_ARCHITECTURE%"=="x86" if not defined PROCESSOR_ARCHITEW6432 (
        set "PY_URL=https://www.python.org/ftp/python/3.12.10/python-3.12.10.exe"
    )
    set "PY_INST=%TEMP%\python-3.12.10-setup.exe"
    where curl.exe >nul 2>&1
    if not errorlevel 1 (
        curl.exe -fsSL "!PY_URL!" -o "!PY_INST!"
    )
    if not exist "!PY_INST!" (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '!PY_URL!' -OutFile '!PY_INST!'"
    )
    if exist "!PY_INST!" (
        echo Running silent Python 3.12.10 setup ^(this may take 1-2 minutes^)...
        "!PY_INST!" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0
        del /q "!PY_INST!" >nul 2>&1
        call :find_python
    )
)

if "!PY_EXE!"=="" (
    echo.
    echo Could not install Python 3.12 automatically.
    echo Please install Python 3.12 from https://www.python.org/downloads/windows/
    echo Make sure to check "Add python.exe to PATH" during installation.
    pause
    exit /b 1
)

echo [1/3] Creating virtual environment with "!PY_EXE!" !PY_ARG!...
"!PY_EXE!" !PY_ARG! -m venv .venv
if errorlevel 1 (
    echo Failed to create virtual environment.
    pause
    exit /b 1
)

echo [2/3] Installing DropSort dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt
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
if exist ".venv" (
    > ".venv\.consent_accepted" echo accepted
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

:find_python
for %%V in (3.12 3.11 3.13 3.10 3.9 3.14) do (
    call :try_py "py" "-%%V"
)
call :try_py "%LocalAppData%\Programs\Python\Launcher\py.exe" "-3.12"
call :try_py "%LocalAppData%\Programs\Python\Python312\python.exe" ""
call :try_py "%LocalAppData%\Programs\Python\Python311\python.exe" ""
call :try_py "%LocalAppData%\Programs\Python\Python313\python.exe" ""
call :try_py "%ProgramFiles%\Python312\python.exe" ""
call :try_py "%ProgramFiles%\Python311\python.exe" ""
call :try_py "py" "-3"
call :try_py "python" ""
goto :eof

:try_py
if not "!PY_EXE!"=="" goto :eof
set "CAND=%~1"
set "CAND_ARG=%~2"
set "VER_TMP=%TEMP%\dropsort_pyver_%RANDOM%.txt"
if "%CAND_ARG%"=="" (
    "%CAND%" -c "import sys" >nul 2>&1 || goto :eof
    "%CAND%" --version > "%VER_TMP%" 2>&1
) else (
    "%CAND%" %CAND_ARG% -c "import sys" >nul 2>&1 || goto :eof
    "%CAND%" %CAND_ARG% --version > "%VER_TMP%" 2>&1
)
for /f "usebackq tokens=2 delims= " %%V in ("%VER_TMP%") do (
    for /f "tokens=1,2 delims=." %%A in ("%%V") do (
        if %%A EQU 3 if %%B GEQ 9 if %%B LEQ 14 (
            set "PY_EXE=%CAND%"
            set "PY_ARG=%CAND_ARG%"
        )
    )
)
del /q "%VER_TMP%" >nul 2>&1
goto :eof
