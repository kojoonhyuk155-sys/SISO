@echo off
chcp 65001 >nul
cd /d "%~dp0"
title SISO 시연 URL 깨우기
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\keep_awake.ps1" %*
pause
