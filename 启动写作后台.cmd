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
"%PY%" -c "import urllib.request as u,sys;sys.exit(0 if b'data-import-file' in u.urlopen('http://127.0.0.1:18647/',timeout=2).read() else 1)" 2>nul
if not errorlevel 1 (
  start "" "http://127.0.0.1:18647/"
  exit /b 0
)
"%PY%" studio.py --port 18647
if errorlevel 1 pause
