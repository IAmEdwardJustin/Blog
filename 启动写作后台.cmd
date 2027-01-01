@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  set "PY=.venv\Scripts\python.exe"
) else (
  set "PY=python"
)
"%PY%" -c "import markdown" 2>nul
if errorlevel 1 (
  echo 请先安装 Python 3 和 Markdown。安装命令为 python -m pip install -r requirements.txt
  pause
  exit /b 1
)
"%PY%" -B launcher.py
if errorlevel 1 pause
