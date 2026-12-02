@echo off
chcp 65001 >nul
title Creator Studio Suite - Unified Launcher
powershell -ExecutionPolicy Bypass -File "%~dp0start-all.ps1" start
pause
