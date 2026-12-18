@echo off
rem ===========================================================================
rem  gigaopg - GigaCode + OpenCode launcher (portable, one click)
rem
rem  Can be:
rem    * double-clicked via start.bat,
rem    * run from any folder once this directory is on PATH,
rem    * called with a prompt:  gigaopg run "your prompt"
rem
rem  All the heavy lifting is done by run_stack.py (robust, no JSON escaping).
rem ===========================================================================
setlocal enableextensions
chcp 65001 >nul 2>&1
cd /d "%~dp0"

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "VENV_PY=%APP_DIR%\.venv\Scripts\python.exe"

rem --- Locate a Python interpreter -------------------------------------------
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY ( where python >nul 2>&1 && set "PY=python" )
if not defined PY (
  echo [ERROR] Python not found. Install Python 3.10+ and tick "Add to PATH".
  echo         https://www.python.org/downloads/
  pause
  exit /b 1
)

rem --- Bootstrap the venv + dependencies on first run ------------------------
if not exist "%VENV_PY%" (
  echo [setup] Creating Python virtual environment ^(first run only^)...
  %PY% -m venv "%APP_DIR%\.venv"
  if errorlevel 1 ( echo [ERROR] venv creation failed. & pause & exit /b 1 )
)
if not exist "%APP_DIR%\.venv\.deps-ok" (
  echo [setup] Installing Python dependencies ^(first run only^)...
  "%VENV_PY%" -m pip install --upgrade pip >nul 2>&1
  "%VENV_PY%" -m pip install --quiet -r "%APP_DIR%\requirements.txt"
  if errorlevel 1 (
    echo [ERROR] pip install failed. Check your internet connection.
    pause
    exit /b 1
  )
  echo ok> "%APP_DIR%\.venv\.deps-ok"
)

rem --- Run the stack (pass through any arguments) ----------------------------
"%VENV_PY%" "%APP_DIR%\run_stack.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [gigaopg] exited with code %RC%.
  pause
)
endlocal
exit /b %RC%
