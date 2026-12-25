@echo off
setlocal
title Relay - Phone connection
cd /d "%~dp0"
if not "%~1"=="" (
  echo Phone access requires normal mode. Run Phone.cmd without arguments.
  exit /b 1
)
if defined RELAY_OFFLINE if not "%RELAY_OFFLINE%"=="0" (
  echo Phone access is disabled for offline Relay.
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Start Relay with Start.cmd before using Phone.cmd.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -E -s -B phone_check.py --phone
set "phone_exit=%errorlevel%"
pause
exit /b %phone_exit%
