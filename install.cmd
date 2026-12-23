@echo off
setlocal
cd /d "%~dp0"
where uv >nul 2>&1
if errorlevel 1 goto usepy
uv venv --allow-existing --python 3.11 .venv || goto failed
uv pip install --python .venv\Scripts\python.exe -r requirements.txt || goto failed
goto assets
:usepy
py -3.11 -m venv .venv || goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt || goto failed
:assets
.venv\Scripts\python.exe -X utf8 prepare.py %* || goto failed
.venv\Scripts\python.exe -X utf8 -c "import streamlink, yt_dlp, clypso_chat;from echo import app;from engine import Engine;print(Engine(device='cpu').translate('Hello everyone'))" || goto failed
exit /b 0
:failed
echo Setup failed. Check uv or Python 3.11, disk space and network.
pause
exit /b 1
