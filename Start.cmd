@echo off
setlocal
title Relay - Local assistant
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -E -s bootstrap.py
    goto end
)
where py >nul 2>&1
if not errorlevel 1 (
    py -3 -E -s bootstrap.py
    goto end
)
where python >nul 2>&1
if not errorlevel 1 (
    python -E -s bootstrap.py
    goto end
)
echo Install Python 3.11 or newer from https://www.python.org/downloads/windows/
echo Then double-click Start.cmd again.
:end
if errorlevel 1 echo Relay stopped. If Python was not found, install it from python.org and retry.
pause
