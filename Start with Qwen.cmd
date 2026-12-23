@echo off
setlocal
title Relay - Qwen and local assistant
cd /d "%~dp0"
set "LMS=%USERPROFILE%\.lmstudio\bin\lms.exe"
set "MODEL=qwen4-35b-a3b-uncensored-heretic-v3"
set "RELAY_LM_PORT=1234"
if not exist "%LMS%" goto unavailable

echo Starting the LM Studio server on this PC...
"%LMS%" server start --bind 127.0.0.1 --port %RELAY_LM_PORT%
if errorlevel 1 goto unavailable
"%LMS%" ps --json | "%SystemRoot%\System32\findstr.exe" /i /l /c:"%MODEL%" >nul
if not errorlevel 1 goto ready

echo Loading Qwen with 32,768 tokens and 28 percent GPU offload...
"%LMS%" load "%MODEL%" --context-length 32768 --gpu 0.28 --parallel 1 --yes
if errorlevel 1 goto unavailable

:ready
rem Relay can outlive LM Studio. Check the server and model before reusing Relay.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -E -s phone_check.py >nul 2>&1
    if not errorlevel 1 (
        if not defined RELAY_NO_BROWSER start "" "http://127.0.0.1:8765/"
        exit /b 0
    )
)
call "%~dp0Start.cmd"
exit /b

:unavailable
echo Could not start Qwen. Open LM Studio and check the model and server.
echo To run Relay separately, use Start.cmd.
pause
exit /b 1
