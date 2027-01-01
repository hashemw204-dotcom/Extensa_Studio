@echo off
cd /d "%~dp0"
call tools\_env.bat || (pause & exit /b 1)
"%VPY%" tools\stop.py
timeout /t 3 >nul
