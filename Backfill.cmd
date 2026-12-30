@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Start Home.cmd first to prepare the tracker.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -u backfill.py
if errorlevel 1 pause
