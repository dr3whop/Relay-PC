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
".venv\Scripts\python.exe" -E -s -B phone_check.py
if errorlevel 1 (
  pause
  exit /b 1
)
cd /d "%SystemRoot%\System32"
echo Run Start.cmd first. Sign in to Tailscale on this PC and phone.
echo This shares only the Relay port with your private Tailscale network.
echo Approve Serve and HTTPS if prompted. Do not select Funnel.
echo Copy the https URL into Relay on this PC under Pair phone.
echo Leave this window open. Press Ctrl+C to stop phone access.
echo.
if exist "%ProgramFiles%\Tailscale\tailscale.exe" (
  "%ProgramFiles%\Tailscale\tailscale.exe" serve 8765
) else (
  echo Install Tailscale from https://tailscale.com/download or open PowerShell
  echo and run tailscale serve 8765 if installed elsewhere.
)
pause
