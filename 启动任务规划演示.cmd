@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv-language\Scripts\python.exe" (
  echo 请先按声音模块说明创建 .venv-language 环境。
  pause
  exit /b 1
)
".venv-language\Scripts\python.exe" -m visual_language_agent.planner_demo %*
set "PLANNER_EXIT=%ERRORLEVEL%"
if not "%PLANNER_EXIT%"=="0" (
  echo 任务规划演示运行失败，请保留窗口中的错误信息。
)
pause
exit /b %PLANNER_EXIT%
