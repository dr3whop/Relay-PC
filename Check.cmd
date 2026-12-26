@echo off
setlocal
title Relay - Local checks
cd /d "%~dp0"
if not exist "tests\__init__.py" (
    echo Restore the tests folder before running Relay's checks.
    exit /b 2
)
if not exist ".venv\Scripts\python.exe" (
    echo Start Relay with Start.cmd once so it can set up the Python packages.
    echo After the unlock screen appears, open Check.cmd again.
    if /i not "%~1"=="--no-pause" pause
    exit /b 2
)
if not "%RELAY_OFFLINE%"=="1" (
    ".venv\Scripts\python.exe" -E -s -B -c "import desktop_stop,sys;sys.exit(not desktop_stop.lm_studio_reachable())"
    if errorlevel 1 echo If you use local models, open LM Studio and start its server on 127.0.0.1:1234.
)
set "RELAY_DISABLE_TOOL_PROVISIONING=1"
".venv\Scripts\python.exe" -E -s -B "tools\patch_report.py"
set "RC=%errorlevel%"
echo.
if /i not "%~1"=="--no-pause" pause
exit /b %RC%
