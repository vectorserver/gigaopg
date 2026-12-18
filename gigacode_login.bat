@echo off
rem ===========================================================================
rem  First-time GigaCode sign-in (device-code flow).
rem  Opens the GitVerse sign-in page in your browser and waits for confirmation.
rem  Run this once per machine before the first start.bat.
rem ===========================================================================
setlocal enableextensions
chcp 65001 >nul 2>&1
cd /d "%~dp0"

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "VENV_PY=%APP_DIR%\.venv\Scripts\python.exe"

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY ( where python >nul 2>&1 && set "PY=python" )
if not defined PY (
  echo [ERROR] Python not found. Install Python 3.10+ and tick "Add to PATH".
  pause
  exit /b 1
)

if not exist "%VENV_PY%" (
  echo [setup] Creating Python virtual environment ^(first run only^)...
  %PY% -m venv "%APP_DIR%\.venv"
  "%VENV_PY%" -m pip install --upgrade pip >nul 2>&1
  "%VENV_PY%" -m pip install -r "%APP_DIR%\requirements.txt"
  echo ok> "%APP_DIR%\.venv\.deps-ok"
)

"%VENV_PY%" "%APP_DIR%\gigacode_login.py"
echo.
pause
endlocal
exit /b 0
