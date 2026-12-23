@echo off
setlocal
title Relay - Local assistant
cd /d "%~dp0"
if /I "%~1"=="--offline" set "RELAY_OFFLINE=1"
if /I "%~1"=="--check-offline" set "RELAY_OFFLINE=1"
if not "%~1"=="" if /I not "%~1"=="--offline" if /I not "%~1"=="--check-offline" goto usage
if "%RELAY_OFFLINE%"=="1" goto offline
if defined RELAY_OFFLINE if not "%RELAY_OFFLINE%"=="0" goto usage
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
pause
exit /b 1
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
if errorlevel 1 echo Relay stopped. If Python was not found, install it from python.org and retry.
pause
exit /b %RELAY_RESULT%
