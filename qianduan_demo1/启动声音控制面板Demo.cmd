@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0.."
set PYTHONUTF8=1
if exist ".venv-language\Scripts\python.exe" (
  ".venv-language\Scripts\python.exe" -m qianduan_demo1.server --open %*
) else (
  python -m qianduan_demo1.server --open %*
)
if errorlevel 1 pause
exit /b %errorlevel%
