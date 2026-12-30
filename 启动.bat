@echo off
chcp 65001 >nul
title DevDict 编程助手
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo [错误] 没找到 python，请先安装 Python 3.11 并勾选 Add to PATH
  pause
  exit /b 1
)

echo 启动 DevDict（托盘常驻，热键 Ctrl+Alt+1）...
python -m devdict
if errorlevel 1 (
  echo.
  echo [启动失败] 首次运行请先执行：pip install -r requirements.txt
  pause
)
