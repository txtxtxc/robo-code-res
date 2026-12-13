@echo off
cd /d "%~dp0"
chcp 936 >nul
set "PYTHONIOENCODING=gbk"
set "PY=C:\Users\35653\AppData\Roaming\tokenworks-desktop-harness\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if exist "%PY%" goto checkarg
set "PY=python"
where python >nul 2>&1
if errorlevel 1 set "PY=py -3"
:checkarg
if not "%~1"=="" goto havedrag
echo 用法一：把一张 .jpg 拖到这个 bat 文件上
echo 用法二：把图片路径粘贴到下面后回车
set /p IMG=
goto run
:havedrag
set "IMG=%~1"
:run
if "%IMG%"=="" goto empty
echo.
echo 正在处理：%IMG%
"%PY%" "zhike\vision\hand_sketch.py" --image "%IMG%" --numbers
echo.
pause
exit /b 0
:empty
echo 没有拿到图片路径，已退出。
pause
exit /b 2
