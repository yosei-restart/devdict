@echo off
chcp 65001 >nul
title 打包 DevDict
cd /d "%~dp0"

echo === 1/3 检查依赖 ===
python -c "import PyInstaller" 2>nul
if errorlevel 1 (
  echo 未装 PyInstaller，正在安装...
  python -m pip install pyinstaller
  if errorlevel 1 goto fail
)

echo === 2/3 打包（onedir） ===
python build_exe.py --clean
if errorlevel 1 goto fail

echo === 3/3 自检打包产物 ===
dist\DevDict\DevDict.exe --version
if errorlevel 1 goto fail

echo.
echo 完成：dist\DevDict\DevDict.exe
echo 分发时把 dist\DevDict\ 整个目录打成 ZIP 即可，LICENSE 与 NOTICE.md 已由打包脚本自动放进去
pause
exit /b 0

:fail
echo.
echo [失败] 请查看上面的错误信息
pause
exit /b 1
