@echo off
setlocal
pushd "%~dp0"
if errorlevel 1 (
  echo Could not open the Runwake folder.
  set "RC=3"
  goto done
)
if defined RUNWAKE_PYTHON (
  set "PY=%RUNWAKE_PYTHON%"
  goto validate
)
set "PY=%~dp0.venv\Scripts\python.exe"
if exist "%PY%" goto validate
set "PY=python"
where python >nul 2>nul
if not errorlevel 1 goto validate
echo Runwake requires Python 3.11 or newer.
echo Create .venv using the README setup commands, or set RUNWAKE_PYTHON to a Python executable.
set "RC=3"
goto cleanup

:validate
"%PY%" -B -c "import sys; assert sys.version_info >= (3, 11), 'Python 3.11 or newer required'; import fastapi, uvicorn, httpx, watchfiles; print('Runwake Python:', sys.executable)"
if errorlevel 1 (
  echo Python or a required dependency is missing. Follow the README setup commands.
  set "RC=3"
  goto cleanup
)
if /i "%~1"=="--check" (
  echo Preflight passed. No service or demo started.
  set "RC=0"
  goto cleanup
)
echo Open http://127.0.0.1:8765 in your browser.
echo Leave this window open. Press Ctrl+C to stop Runwake.
"%PY%" -B runwake.py dashboard
set "RC=%ERRORLEVEL%"

:cleanup
popd
:done
if not "%RC%"=="0" echo Runwake exited with code %RC%.
if /i not "%~1"=="--check" pause
exit /b %RC%
