@echo off
chcp 936 >nul
cd /d "%~dp0"
echo 正在创建桌面快捷方式「A股量化终端」...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\make_shortcut.ps1"
if errorlevel 1 (
  echo [失败] 快捷方式创建失败，可直接双击「启动终端.bat」使用。
) else (
  echo [完成] 桌面已生成「A股量化终端」，双击即可启动。
)
pause