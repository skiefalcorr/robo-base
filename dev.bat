@echo off
REM ============================================================
REM  robo-base — quick dev launcher
REM  Starts pi-node (mock) + pc-dash (Vite dev server)
REM  Usage: dev.bat [--port 8000] [--dash-port 5173]
REM ============================================================
setlocal enabledelayedexpansion

set PI_PORT=8000
set DASH_PORT=5173

REM Parse args
:parse_args
if "%~1"=="" goto :start
if "%~1"=="--port" (
    set PI_PORT=%~2
    shift & shift
    goto :parse_args
)
if "%~1"=="--dash-port" (
    set DASH_PORT=%~2
    shift & shift
    goto :parse_args
)
shift
goto :parse_args

:start
echo.
echo  ============================================
echo   robo-base dev launcher
echo   pi-node  → http://localhost:%PI_PORT%
echo   pc-dash  → http://localhost:%DASH_PORT%
echo  ============================================
echo.

REM --- Start pi-node ---
echo [1/2] Starting pi-node (mock mode, port %PI_PORT%)...
start "pi-node" /min cmd /c "cd /d %~dp0pi-node && ..\.venv\Scripts\python.exe main.py --profile ../shared/profiles/pan_tilt_v1.yaml --mock --port %PI_PORT%"

REM Wait for pi-node to be ready
echo       Waiting for pi-node...
:wait_pi
timeout /t 1 /nobreak >nul
%~dp0.venv\Scripts\python.exe -c "import urllib.request; urllib.request.urlopen('http://localhost:%PI_PORT%/api/v1/manifest', timeout=1)" >nul 2>&1
if errorlevel 1 goto :wait_pi
echo       pi-node is up.

REM --- Start pc-dash ---
echo [2/2] Starting pc-dash (Vite dev, port %DASH_PORT%)...
start "pc-dash" /min cmd /c "cd /d %~dp0pc-dash && npm run dev -- --port %DASH_PORT%"

REM Wait a moment then open browser
timeout /t 3 /nobreak >nul
start http://localhost:%DASH_PORT%

echo.
echo  Both services are running. Close the terminal windows to stop.
echo  pi-node:  http://localhost:%PI_PORT%
echo  pc-dash:  http://localhost:%DASH_PORT%
echo.
endlocal
