@echo off
chcp 65001 >nul
title 持仓地图同步服务
cd /d "%~dp0"
echo 正在打开持仓地图，后台服务会自动启动。
echo Webull 要求验证时，在手机 App 完成即可，网页会自动继续同步。
python portfolio_launcher.py
if errorlevel 1 pause
