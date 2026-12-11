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
".venv-language\Scripts\python.exe" -c "import transitions" >nul 2>nul
if errorlevel 1 (
  echo 请先执行：.venv-language\Scripts\python.exe -m pip install -r visual_language_agent\requirements.txt
  pause
  exit /b 1
)
".venv-language\Scripts\python.exe" -m visual_language_agent.demo %*
set "AGENT_EXIT=%ERRORLEVEL%"
if not "%AGENT_EXIT%"=="0" (
  echo 理解 Agent 运行失败，请保留窗口中的错误信息。
)
pause
exit /b %AGENT_EXIT%
