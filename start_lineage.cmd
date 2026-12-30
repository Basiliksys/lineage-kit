@echo off
setlocal
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_lineage.ps1"
if errorlevel 1 (
  echo.
  echo [ERROR] Setup exited with code %errorlevel%. See QUICKSTART.md for fixes.
  pause
  exit /b %errorlevel%
)
pause
