@echo off
rem Starts Media Downloader from source (the packaged build uses MediaDownloader.exe).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo No virtualenv yet. Run first:
  echo   python -m venv .venv
  echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
  pause
  exit /b 1
)
".venv\Scripts\python.exe" app\launcher.py
