@echo off
setlocal
title Relay - Qwen and local assistant
cd /d "%~dp0"
if /I "%~1"=="--offline" goto offline
if /I "%~1"=="--check-offline" goto offline
if not "%~1"=="" (
    echo Use this shortcut normally, with --offline or with --check-offline.
    exit /b 2
)
if "%RELAY_OFFLINE%"=="1" goto offline
if defined RELAY_OFFLINE if not "%RELAY_OFFLINE%"=="0" goto offline
rem Check the running profile before touching LM Studio, even on a fresh checkout.
set "RELAY_PY=.venv\Scripts\python.exe"
set "PY_ARG="
if not exist "%RELAY_PY%" (
    where py >nul 2>&1
    if not errorlevel 1 (
        set "RELAY_PY=py"
        set "PY_ARG=-3"
    ) else (
        set "RELAY_PY=python"
    )
)
"%RELAY_PY%" %PY_ARG% -E -s -B phone_check.py --before-model
if errorlevel 1 (
    pause
    exit /b 1
)
set "LMS=%USERPROFILE%\.lmstudio\bin\lms.exe"
if not exist "%LMS%" goto server_unavailable
"%RELAY_PY%" %PY_ARG% -E -s -B -c "import desktop_stop,sys;sys.exit(not desktop_stop.lm_studio_reachable())"
if not errorlevel 1 goto preset

echo Starting the LM Studio server on this PC...
"%RELAY_PY%" %PY_ARG% -E -s -B -c "import desktop_stop,sys;sys.exit(not desktop_stop.start_lm_studio_server(sys.argv[1:]))" "%LMS%"
if errorlevel 1 goto server_unavailable
:preset
rem Only the exit code is read here. Never pass a profile string to cmd.
"%RELAY_PY%" %PY_ARG% -E -s -B -c "import bootstrap,sys;sys.exit(bootstrap.startup_preset())"
if errorlevel 13 goto unavailable
if errorlevel 12 goto ora
if errorlevel 11 goto legacy
if errorlevel 10 goto compact
if errorlevel 1 goto unavailable
echo Skipping automatic model loading. If needed, load your saved Chat model in LM Studio.
goto ready

:ora
"%RELAY_PY%" %PY_ARG% -E -s -B -c "import bootstrap,sys;sys.exit(bootstrap.preload_ora(sys.argv[1:]))" "%LMS%"
if errorlevel 1 goto unavailable
goto ready

:compact
set "MODEL=qwen3.5-9b"
set "CONTEXT=8192"
set "GPU=max"
goto preload

:legacy
set "MODEL=qwen4-35b-a3b-uncensored-heretic-v3"
set "CONTEXT=32768"
set "GPU=0.28"

:preload
"%LMS%" ps --json | "%SystemRoot%\System32\findstr.exe" /i /l /c:"%MODEL%" >nul
if not errorlevel 1 goto ready

echo Loading %MODEL% with %CONTEXT% tokens...
"%LMS%" load "%MODEL%" --context-length %CONTEXT% --gpu %GPU% --parallel 1 --yes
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

:offline
if /I "%~1"=="--check-offline" (
    call "%~dp0Start.cmd" --check-offline
) else (
    call "%~dp0Start.cmd" --offline
)
exit /b

:server_unavailable
echo Open LM Studio and start its local server on 127.0.0.1:1234, then try again or use Start.cmd for Relay alone.
pause
exit /b 1

:unavailable
echo Could not start Qwen. Open LM Studio and check the model and server.
echo To run Relay separately, use Start.cmd.
pause
exit /b 1
