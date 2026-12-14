@echo off
setlocal
rem Runs Kutu's tests (a few minutes; several run side by side). Needs Kutu.bat to have been run once, and Kutu to have installed
rem its helpers. Your history and settings aren't touched: every test uses its own empty Kutu folder.
cd /d "%~dp0"
set "VENV=%LOCALAPPDATA%\Kutu\venv"
if not exist "%VENV%\.kutu_ready" (
  echo Run Kutu.bat once first so the environment gets set up.
  pause
  exit /b 1
)
"%VENV%\Scripts\python.exe" -m pip install --disable-pip-version-check -q "pytest>=8" "pytest-xdist>=3.5"
"%VENV%\Scripts\python.exe" -m pytest %*
pause
