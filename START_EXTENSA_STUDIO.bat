@echo off
title EXTENSA STUDIO
cd /d "%~dp0"
call tools\_env.bat || goto fail
"%VPY%" -m backend.main %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo.
echo EXTENSA STUDIO did not start correctly. Read the message above; README.md has a troubleshooting table.
pause
exit /b 1
