@echo off
setlocal
cd /d "%~dp0"

echo [1/4] Checking ffmpeg...
where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo ffmpeg not found - installing with winget...
  winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
  echo.
  echo ffmpeg installed. CLOSE this window and run setup.bat again so Windows picks it up.
  pause
  exit /b
)

echo [2/4] Creating Python environment...
set "PYOK=import sys,struct;sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,13) and struct.calcsize('P')==8 else 1)"
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -c "%PYOK%" || (
    echo Existing environment uses an unsupported Python - rebuilding...
    rmdir /s /q .venv
  )
)
set PY=
for %%V in (3.12 3.11 3.13 3.10) do (
  if not defined PY (py -%%V -c "%PYOK%" >nul 2>nul && set "PY=py -%%V")
)
if not defined PY (
  echo.
  echo Python 3.12 64-bit is required. Newer versions such as 3.14 are not supported yet.
  echo Download: https://www.python.org/downloads/release/python-31210/
  echo Choose "Windows installer 64-bit" and tick "Add python.exe to PATH".
  echo Your current Python can stay installed. Then run setup.bat again.
  pause
  exit /b
)
echo Using: %PY%
if exist .venv\setup.ok del .venv\setup.ok
if not exist .venv %PY% -m venv .venv

echo [3/4] Installing packages (first time takes a few minutes)...
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
  echo Package install failed - see the messages above.
  pause
  exit /b
)

> .venv\setup.ok echo ok
echo [4/4] API key...
if exist .env goto done
set /p KEY=Paste your Anthropic API key and press Enter: 
> .env echo ANTHROPIC_API_KEY=%KEY%

:done
echo.
echo Setup complete. Double-click run.bat to start.
pause
