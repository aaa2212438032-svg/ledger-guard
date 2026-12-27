@echo off
chcp 65001 >nul
setlocal

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo [LedgerGuard] 未找到 .venv 虚拟环境，请先安装 Python 依赖。
  pause
  exit /b 1
)

if not exist "web\dist\index.html" (
  echo [LedgerGuard] 正在构建前端静态资源（首次启动稍候）...
  pushd web
  call npm run build
  popd
)

echo [LedgerGuard] 启动单端口服务：http://127.0.0.1:8000
start "" http://127.0.0.1:8000
.\.venv\Scripts\python.exe -m uvicorn src.api:app --host 127.0.0.1 --port 8000
