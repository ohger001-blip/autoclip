@echo off
cd /d "%~dp0"
if not exist .venv\setup.ok (
  echo Setup has not been completed yet.
  echo Please double-click setup.bat first, wait until it says "Setup complete", then run this again.
  pause
  exit /b
)
:start
.venv\Scripts\python.exe app.py
if %errorlevel%==42 (
  echo Restarting after update...
  timeout /t 2 /nobreak >nul
  goto start
)
pause
