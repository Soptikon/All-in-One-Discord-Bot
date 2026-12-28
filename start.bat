@echo off
rem Runs the bot in this window. Restarts it after a crash and never runs it twice at once.
setlocal
title Sop's Services bot
pushd "%~dp0" || goto :end
if not exist .venv\Scripts\python.exe (
    echo Run install.bat first.
    goto :end
)
set "FREE="
2>nul (
    9>.bot.lock (
        set "FREE=1"
        call :run
    )
)
if not defined FREE echo The bot is already running in another window.
:end
echo.
pause
exit /b

:run
echo The bot runs as long as this window is open.
:again
.venv\Scripts\python.exe bot.py 2>&1
rem 2 = an error a restart won't fix (wrong token, intent turned off); 0 = stopped
if %errorlevel%==2 exit /b
if %errorlevel%==0 exit /b
echo The bot stopped, starting again in 10 seconds.
timeout /t 10 /nobreak >nul
goto :again
