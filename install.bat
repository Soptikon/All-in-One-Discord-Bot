@echo off
rem Installation on Windows: double-click. Can be run again, the token and data stay.
setlocal
title Sop's Services bot
pushd "%~dp0" || goto :end
echo Sop's Services bot: installation

set "PY="
for %%P in ("py -3" "python") do if not defined PY (
    %%~P -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && set "PY=%%~P"
)
if not defined PY (
    echo.
    echo Python 3.10 or newer is required. The download page will open now.
    echo Install Python, tick "Add python.exe to PATH" and run install.bat again.
    start "" https://www.python.org/downloads/
    goto :end
)

echo Installing libraries, this can take a minute...
.venv\Scripts\python.exe -m pip --version >nul 2>&1 || %PY% -m venv --clear .venv || goto :failed
.venv\Scripts\python.exe -m pip install -q --disable-pip-version-check -r requirements.txt || goto :failed

.venv\Scripts\python.exe install.py || goto :end

echo Installed. Next time, start the bot with start.bat.
echo.
popd
call "%~dp0start.bat"
exit /b

:failed
echo.
echo Installing the libraries failed. Check your internet connection and run install.bat again.
:end
echo.
pause
