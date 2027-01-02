@echo off
setlocal
set "BOYO_LOCAL=%~dp0..\local"
set "PYTHONDONTWRITEBYTECODE=1"
if not exist "%BOYO_LOCAL%\environment\Scripts\pythonw.exe" (
  echo Development environment is missing. Run the setup PowerShell script first.
  pause
  exit /b 1
)
start "Boyo" "%BOYO_LOCAL%\environment\Scripts\pythonw.exe" "%~dp0launcher.py"
exit /b 0
