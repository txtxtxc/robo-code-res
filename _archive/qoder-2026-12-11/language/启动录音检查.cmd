@echo off
cd /d "%~dp0..\.."
if not exist ".venv-language\Scripts\python.exe" (
    echo Python environment missing. See zhike/language/STEP_01_RECORDING.md
    pause
    exit /b 1
)
".venv-language\Scripts\python.exe" -m zhike.language.recording_app
if errorlevel 1 pause
