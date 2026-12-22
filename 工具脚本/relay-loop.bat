@echo off
cd /d "%~dp0"
:loop
node ai-failover.mjs
timeout /t 3 /nobreak >nul
goto loop
