@echo off
chcp 936 >nul
set "PYTHONIOENCODING=gbk"
title A股量化终端
cd /d "%~dp0"

rem ---------- 1) 找 Python：优先项目 venv，其次已知本地解释器 ----------
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

if not defined PY (
  for %%P in ("D:\tools\env\python\python.exe" "D:\AI\tools\python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe") do (
    if not defined PY if exist %%~P set "PY=%%~P"
  )
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [错误] 未找到 Python 3.10+，请先安装并勾选 Add to PATH
  pause
  exit /b 1
)

rem ---------- 2) 首次运行：建 venv 并装依赖 ----------
if not exist ".venv\Scripts\python.exe" (
  echo [1/3] 首次运行，正在创建独立环境 .venv ...
  "%PY%" -m venv .venv
  if errorlevel 1 (
    echo [错误] 虚拟环境创建失败
    pause
    exit /b 1
  )
  echo [2/3] 安装依赖 flask pandas numpy requests ...
  ".venv\Scripts\python.exe" -m pip install -q --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -q flask pandas numpy requests
  if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络，可配置国内镜像后重试
    pause
    exit /b 1
  )
)

rem ---------- 3) 已在运行就直接开页面 ----------
netstat -ano | findstr /c:":8765" | findstr /c:"LISTENING" >nul 2>nul
if not errorlevel 1 (
  echo [提示] 8765 端口已在监听，终端可能已在运行，直接打开浏览器。
  start "" http://127.0.0.1:8765
  exit /b 0
)

rem ---------- 4) 起服务：本窗口前台跑，关掉窗口即停 ----------
echo [3/3] 启动服务 http://127.0.0.1:8765 ，浏览器 3 秒后自动打开；关闭本窗口即停止服务。
start "" /min cmd /c "ping -n 4 127.0.0.1 >nul & start "" http://127.0.0.1:8765"
".venv\Scripts\python.exe" app.py
set "RC=%ERRORLEVEL%"
echo.
echo 服务已退出，退出码 %RC%
if not "%RC%"=="0" echo [错误] 启动失败：把上面几行报错发我；也可在项目目录手动执行 .venv\Scripts\python.exe app.py 看完整堆栈。
pause