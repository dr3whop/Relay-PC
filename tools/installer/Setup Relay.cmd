@echo off
setlocal
cd /d "%~dp0..\.."
where py >nul 2>&1
if errorlevel 1 goto python
py -3 -E -s -B "tools\installer\setup.py"
goto result
:python
python -E -s -B "tools\installer\setup.py"
:result
if errorlevel 1 (
    echo Setup stopped. Review the message above.
    pause
    exit /b 1
)
call "Start Relay.cmd"
exit /b %errorlevel%
