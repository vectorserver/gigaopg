@echo off
rem ===========================================================================
rem  Install the "gigaopg" command into the current user's PATH.
rem  After this, you can type  gigaopg  from any folder to launch the stack.
rem  Run once. Uses only current-user settings (no administrator rights).
rem ===========================================================================
setlocal enableextensions
chcp 65001 >nul 2>&1
cd /d "%~dp0"

set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"

echo Installing the "gigaopg" command...
echo   Folder: %APP_DIR%

rem Read the current user PATH and append our folder if missing.
for /f "usebackq tokens=2,*" %%a in (`reg query "HKCU\Environment" /v Path 2^>nul`) do set "USERPATH=%%b"
if not defined USERPATH set "USERPATH="

echo %USERPATH% | find /i "%APP_DIR%" >nul
if not errorlevel 1 (
  echo   Already present in PATH - nothing to do.
) else (
  if defined USERPATH (
    setx PATH "%USERPATH%;%APP_DIR%" >nul
  ) else (
    setx PATH "%APP_DIR%" >nul
  )
  echo   Added to your user PATH.
)

echo.
echo Done. Open a NEW terminal and run:  gigaopg
echo.
pause
endlocal
exit /b 0
