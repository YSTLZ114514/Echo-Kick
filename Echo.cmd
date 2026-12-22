@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
if not exist "models\small.en\model.bin" goto setup
if not exist "models\translate-en_zh-1_9\model\model.bin" goto setup
goto launch
:setup
call install.cmd
if errorlevel 1 exit /b 1
:launch
start "" ".venv\Scripts\pythonw.exe" -X utf8 echo.py
