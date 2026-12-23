@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动林泽本地服务端（http://127.0.0.1:8765）...
where python >nul 2>nul
if errorlevel 1 (
  echo [提示] 未检测到 Python 3，请先从 https://www.python.org/downloads/ 安装 Python 3.10+。
  pause
  exit /b 1
)
python -m muse serve --port 8765
pause
