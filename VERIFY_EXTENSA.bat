@echo off
cd /d "%~dp0"
call tools\_env.bat || (pause & exit /b 1)
"%VPY%" tools\verify_extensa.py
pause
