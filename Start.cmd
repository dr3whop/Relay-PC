@echo off
setlocal
title Relay - Local assistant
cd /d "%~dp0"
if /I "%~1"=="--offline" set "RELAY_OFFLINE=1"
if /I "%~1"=="--check-offline" set "RELAY_OFFLINE=1"
if not "%~1"=="" if /I not "%~1"=="--offline" if /I not "%~1"=="--check-offline" goto usage
if "%RELAY_OFFLINE%"=="1" goto offline
if defined RELAY_OFFLINE if not "%RELAY_OFFLINE%"=="0" goto usage
set "RELAY_PY=.venv\Scripts\python.exe"
set "PY_ARG="
if exist "%RELAY_PY%" goto launch
where py >nul 2>&1
if not errorlevel 1 (
    set "RELAY_PY=py"
    set "PY_ARG=-3"
    goto launch
)
where python >nul 2>&1
if not errorlevel 1 (
    set "RELAY_PY=python"
    goto launch
)
echo Install Python 3.11 or newer from https://www.python.org/downloads/windows/
echo Then double-click Start.cmd again.
pause
exit /b 1
:launch
rem Relay adds Spotlight and tray controls after startup. Set RELAY_NO_TRAY=1 to hide them.
"%RELAY_PY%" %PY_ARG% -E -s -B -c "import desktop_stop,sys;sys.exit(not desktop_stop.relay_port_available())"
if errorlevel 1 (
    echo Relay could not use port 8765. If Relay is already open, visit http://127.0.0.1:8765/ or close its window before restarting.
    pause
    exit /b 1
)
"%RELAY_PY%" %PY_ARG% -E -s bootstrap.py
goto end
:offline
if not defined RELAY_PYTHON set "RELAY_PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%RELAY_PYTHON%" (
    echo Set RELAY_PYTHON to a matching installed python.exe. See docs\OFFLINE.md.
    pause
    exit /b 1
)
if /I "%~1"=="--check-offline" goto checkoffline
"%RELAY_PYTHON%" -E -s bootstrap.py --offline
exit /b %errorlevel%
:checkoffline
"%RELAY_PYTHON%" -E -s bootstrap.py --check-offline
exit /b %errorlevel%
:usage
echo Use Start.cmd, Start.cmd --offline or Start.cmd --check-offline.
exit /b 2
:end
set "RELAY_RESULT=%errorlevel%"
if not "%RELAY_RESULT%"=="0" echo Relay stopped with exit code %RELAY_RESULT%. See the message above for details.
pause
exit /b %RELAY_RESULT%
