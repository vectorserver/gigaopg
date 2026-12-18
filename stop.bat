@echo off
rem ===========================================================================
rem  Stop the GigaCode proxy and the private OpenCode server started by gigaopg.
rem  Only stops processes listening on the configured ports; the shared OpenCode
rem  background service used by other agents is left untouched.
rem ===========================================================================
setlocal enableextensions
chcp 65001 >nul 2>&1
cd /d "%~dp0"

if not defined PROXY_PORT set "PROXY_PORT=8788"
if not defined OC_PORT    set "OC_PORT=61999"

echo Stopping processes on port %PROXY_PORT% (GigaCode proxy) ...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":%PROXY_PORT% "') do (
  echo   taskkill /PID %%p
  taskkill /PID %%p /F >nul 2>&1
)

echo Stopping processes on port %OC_PORT% (private OpenCode server) ...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":%OC_PORT% "') do (
  echo   taskkill /PID %%p
  taskkill /PID %%p /F >nul 2>&1
)

echo Done.
endlocal
exit /b 0
