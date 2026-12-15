@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

set "PY_EXE="
set "PY_ARG="
call :find_python

if "!PY_EXE!"=="" (
    echo ==========================================
    echo   DropSort - Preparing Python Runtime
    echo ==========================================
    echo.
    echo Compatible Python ^(3.9-3.14^) was not found.
    echo Installing Python 3.12.10 automatically...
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
        echo Running silent Python 3.12.10 setup ^(1-2 minutes^)...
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

set "PYTHONPATH=%~dp0."
"!PY_EXE!" !PY_ARG! -m dropsort.installer --project-root "%~dp0." %*
if errorlevel 1 (
    echo.
    pause
    exit /b 1
)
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
