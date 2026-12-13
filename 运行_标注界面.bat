@echo off
cd /d "%~dp0"
chcp 936 >nul
set "PYTHONIOENCODING=gbk"
set "PY=C:\Users\35653\AppData\Roaming\tokenworks-desktop-harness\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if exist "%PY%" goto run
set "PY=python"
where python >nul 2>&1
if errorlevel 1 set "PY=py -3"
:run
echo 正在启动「手部关键点」界面...
"%PY%" "zhike\vision\hand_sketch_gui.py"
if errorlevel 1 (
  echo.
  echo 启动失败：请把上面的报错截图发给我。
  pause
)
