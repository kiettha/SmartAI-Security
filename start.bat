@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment .venv not found in C:\SmartAI-Security
    pause
    exit /b 1
)

REM Prevent running a second Web Control Center instance (avoids MQTT Client ID & Telegram polling conflicts)
netstat -ano | findstr ":5000 " | findstr "LISTENING" >nul
if %errorlevel%==0 (
    echo [INFO] SMART AI SECURITY Web Control Center is already listening on http://127.0.0.1:5000
    start "" "http://127.0.0.1:5000"
    exit /b 0
)

echo Starting SMART AI SECURITY Local Control Center on http://127.0.0.1:5000 ...
set PYTHONPATH=%~dp0
start "SMART AI SECURITY - Web Control Center" "%~dp0.venv\Scripts\python.exe" -m web.app

timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:5000"
endlocal
