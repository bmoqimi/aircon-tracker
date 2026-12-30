@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe goto deps
where py >nul 2>nul
if errorlevel 1 (python -m venv .venv) else (py -3 -m venv .venv)
if errorlevel 1 goto failed
:deps
.venv\Scripts\python.exe -c "import sys; assert sys.version_info >= (3,12)"
if errorlevel 1 goto failed
.venv\Scripts\python.exe -c "import brotli,aiomelcloudhome,pymelcloud,aiohttp" 2>nul
if not errorlevel 1 goto run
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
:run
.venv\Scripts\python.exe monitor.py
set "result=%errorlevel%"
pause
exit /b %result%
:failed
echo Install Python 3.12 or newer from python.org and check internet access. Extract a fresh copy and retry.
pause
exit /b 1
