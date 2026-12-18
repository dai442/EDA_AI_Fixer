@echo off
setlocal
wsl.exe bash -lc "cd ~/EDA_AI_Fixer && ./web/stop.sh"
exit /b %errorlevel%
