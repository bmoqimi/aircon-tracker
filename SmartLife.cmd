@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Start Home.cmd first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-smartlife.txt
if errorlevel 1 exit /b 1
echo Open http://127.0.0.1:18797/ for Smart Life. Keep this window open.
.venv\Scripts\python.exe smartlife.py
