@echo off
rem Finds Python and prepares the private environment. Called by the other scripts.
set "ROOT=%~dp0.."
set "VPY=%ROOT%\.venv\Scripts\python.exe"
if exist "%VPY%" (
  "%VPY%" -c "import starlette, uvicorn, httpx" >nul 2>&1 && exit /b 0
)
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1 && set "PY=python"
if not defined PY (
  echo ERROR: Python 3.10 or newer was not found.
  echo Install it from https://www.python.org/downloads/windows/ and tick "Add python.exe to PATH".
  exit /b 1
)
echo First run: creating the private environment in .venv ...
%PY% -m venv --clear "%ROOT%\.venv" || (echo ERROR: could not create the environment. & exit /b 1)
"%VPY%" -m pip install --disable-pip-version-check -q --no-index --find-links "%ROOT%\vendor\wheels" -r "%ROOT%\requirements.txt"
if errorlevel 1 (
  echo Bundled packages did not fit this Python. Trying the internet once...
  "%VPY%" -m pip install --disable-pip-version-check -q -r "%ROOT%\requirements.txt" || (echo ERROR: dependency installation failed. & exit /b 1)
)
exit /b 0
