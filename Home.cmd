@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
if errorlevel 1 goto failed
.venv\Scripts\python.exe -c "import win32cred, tzdata, pymelcloud, aiomelcloudhome, brotli, aiohttp, mijiaAPI, tuya_sharing, qrcode, PIL" 2>nul
if errorlevel 1 .venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-xiaomi.txt -r requirements-smartlife.txt
if errorlevel 1 goto failed
echo Open http://127.0.0.1:18793/
start "" ".venv\Scripts\pythonw.exe" background.py --watch
if not errorlevel 1 exit /b
:failed
pause
