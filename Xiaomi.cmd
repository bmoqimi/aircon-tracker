@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Start Home.cmd first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -c "import mijiaAPI, qrcode" 2>nul
if errorlevel 1 .venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-xiaomi.txt
if errorlevel 1 exit /b 1
echo Open http://127.0.0.1:18794/ to connect Xiaomi Home. Keep this window open.
.venv\Scripts\python.exe xiaomi_gateway.py
