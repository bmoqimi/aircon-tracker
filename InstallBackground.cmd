@echo off
cd /d "%~dp0"
.venv\Scripts\python.exe install_background.py
if errorlevel 1 (
  echo Windows could not register automatic startup. Running for this sign-in only.
  start "" ".venv\Scripts\pythonw.exe" background.py --watch
  pause
  exit /b 1
)
