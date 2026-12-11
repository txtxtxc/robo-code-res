@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0..\.."
set PYTHONUTF8=1
if not exist ".venv-language\Scripts\python.exe" (
    python -m venv .venv-language
    if errorlevel 1 goto failed
)
".venv-language\Scripts\python.exe" -m pip install -r zhike/language/requirements-recording.txt -r zhike/language/requirements-asr.txt -r visual_language_agent/requirements.txt --index-url https://pypi.tuna.tsinghua.edu.cn/simple
if errorlevel 1 goto failed
".venv-language\Scripts\python.exe" -m zhike.language.asr --prepare
if errorlevel 1 goto failed
echo Setup complete. Open the voice-to-text Demo CMD.
pause
exit /b 0
:failed
echo Setup failed. Please copy the error text above.
pause
exit /b 1
