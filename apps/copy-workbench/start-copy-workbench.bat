@echo off
chcp 65001 >nul
title Creator Studio - Copy Workbench (http://127.0.0.1:8765)

netstat -ano | findstr /R ":8765 .*LISTENING" >nul 2>&1
if %errorlevel%==0 (
    echo Copy Workbench is already running on http://127.0.0.1:8765
    start "" "http://127.0.0.1:8765"
    timeout /t 2 /nobreak >nul
    exit /b 0
)

cd /d "%~dp0"
echo ========================================================
echo   Copy Workbench (Creator Studio)
echo   URL: http://127.0.0.1:8765
echo ========================================================
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8765"
python server.py
pause
