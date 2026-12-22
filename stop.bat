@echo off
setlocal
cd /d "%~dp0"

set PID_FILE=%~dp0database\web.pid
if exist "%PID_FILE%" (
    set /p WEB_PID=<"%PID_FILE%"
    if not "%WEB_PID%"=="" (
        echo Stopping SMART AI SECURITY Web Control Center PID %WEB_PID%...
        taskkill /PID %WEB_PID% /F >nul 2>&1
    )
    del /q "%PID_FILE%" >nul 2>&1
)

REM Fallback: stop any python process running "-m web.app" without touching ai_mqtt_camera.py
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*-m web.app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

echo SMART AI SECURITY Web Control Center stopped.
endlocal
