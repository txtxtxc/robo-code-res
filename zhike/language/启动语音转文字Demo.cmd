@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0..\.."
set PYTHONUTF8=1
if not exist ".venv-language\Scripts\python.exe" (
    echo Project environment missing. Run the ASR setup CMD first.
    pause
    exit /b 1
)
".venv-language\Scripts\python.exe" -m zhike.language.auto_recording_app --asr %*
if errorlevel 1 pause
