@echo off
setlocal
echo Checking PinchTab server on http://127.0.0.1:9867 ...
pinchtab health >nul 2>&1
if %errorlevel%==0 (
  echo [OK] PinchTab already running on 127.0.0.1:9867
  exit /b 0
)

echo Starting PinchTab server in background ...
powershell -NoProfile -Command "Start-Process -FilePath 'pinchtab' -ArgumentList 'server' -WindowStyle Hidden"

set /a tries=0
:wait_loop
set /a tries+=1
powershell -NoProfile -Command "Start-Sleep -Seconds 1" >nul 2>&1
pinchtab health >nul 2>&1
if %errorlevel%==0 (
  echo [OK] PinchTab is ready on http://127.0.0.1:9867
  echo One-time FamilySearch login:
  echo   .\.venv\Scripts\python.exe scripts/pinchtab_probe.py handoff --url "https://www.familysearch.org"
  exit /b 0
)
if %tries% lss 15 goto wait_loop

echo [ERROR] PinchTab did not respond within 15s. Run "pinchtab doctor" to diagnose.
exit /b 1
