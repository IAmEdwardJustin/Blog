@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY call :try_python python
if not defined PY (
  for /d %%D in ("%LOCALAPPDATA%\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.*") do call :try_python "%%~fD\python.exe"
)
if not defined PY (
  echo 未找到可运行的 Python 3。请安装 Python 3 并勾选“Add python.exe to PATH”，或把 Python 加入 PATH 后重试。
  pause
  exit /b 1
)
"%PY%" -c "import markdown" 2>nul
if errorlevel 1 (
  echo 已找到 Python，但缺少 Markdown。请运行：
  echo "%PY%" -m pip install -r requirements.txt
  pause
  exit /b 1
)
"%PY%" -B launcher.py
if errorlevel 1 pause
exit /b 0

:try_python
if defined PY exit /b 0
"%~1" -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0
