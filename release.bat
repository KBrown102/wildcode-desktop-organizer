@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
title WildCode 桌面整理 一键发版

py -3.12 "tools\release.py" %*
set "RC=%errorlevel%"
echo.
if "%RC%"=="0" (echo [完成] 发版脚本执行成功) else (echo [失败] 发版脚本退出码 %RC%)
pause
exit /b %RC%
