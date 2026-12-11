@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist ".venv-language\Scripts\python.exe" (
  echo 请先按声音模块说明创建 .venv-language 环境并准备 ASR 模型。
  pause
  exit /b 1
)
".venv-language\Scripts\python.exe" -c "import transitions" >nul 2>nul
if errorlevel 1 (
  echo 请先执行：.venv-language\Scripts\python.exe -m pip install -r visual_language_agent\requirements.txt
  pause
  exit /b 1
)
".venv-language\Scripts\python.exe" -m zhike.language.auto_recording_app --asr --agent %*
set "DEMO_EXIT=%ERRORLEVEL%"
if not "%DEMO_EXIT%"=="0" pause
exit /b %DEMO_EXIT%
