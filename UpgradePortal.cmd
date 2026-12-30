@echo off
setlocal
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import psutil" 2>nul
if errorlevel 1 (
  "%PY%" -m pip install --only-binary=:all: "psutil>=7,<8"
  if errorlevel 1 goto failed
)
"%PY%" upgrade_portal.py
if errorlevel 1 goto failed
exit /b 0
:failed
echo Upgrade incomplete. See private-data\portal-upgrade.log for the last check.
pause
exit /b 1
