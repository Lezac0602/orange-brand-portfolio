@echo off
chcp 65001 >nul
cd /d "%~dp0"
python portfolio_launcher.py --install
if errorlevel 1 (
    pause
    exit /b 1
)
python portfolio_launcher.py
pause
