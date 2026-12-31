@echo off
title Strategy Lab
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up. This takes a minute or two.
  python -m venv .venv || goto :error
  ".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt || goto :error
)
".venv\Scripts\python.exe" server.py || goto :stopped
goto :eof
:error
echo Setup failed. Check that Python 3.12 or newer is installed and that you are online.
pause
goto :eof
:stopped
echo The app stopped. If it says the address is already in use, it is already running at http://127.0.0.1:8010
pause
