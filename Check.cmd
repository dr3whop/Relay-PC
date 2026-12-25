@echo off
setlocal
title Relay - Local checks
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Start Relay with Start.cmd once so it can set up the Python packages.
    echo After the unlock screen appears, open Check.cmd again.
    if /i not "%~1"=="--no-pause" pause
    exit /b 2
)
set "RELAY_DISABLE_TOOL_PROVISIONING=1"
".venv\Scripts\python.exe" -E -s -B "tools\patch_report.py"
set "RC=%errorlevel%"
echo.
if /i not "%~1"=="--no-pause" pause
exit /b %RC%
