@echo off
setlocal
title Relay - Live Desktop Preview
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo This preview needs a prepared Relay environment. See docs\LIVE_DESKTOP.md.
    pause
    exit /b 1
)
echo Live Desktop preview uses separate chats and files. Stop the other copy first.
".venv\Scripts\python.exe" -E -s -B -u relay.py --live-preview
set "RELAY_RESULT=%errorlevel%"
if not "%RELAY_RESULT%"=="0" if /I not "%~1"=="--no-pause" pause
exit /b %RELAY_RESULT%
