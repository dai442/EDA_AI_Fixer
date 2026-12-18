@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0studio.ps1" -Replay
exit /b %errorlevel%
