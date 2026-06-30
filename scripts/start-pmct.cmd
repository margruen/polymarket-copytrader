@echo off
REM Always-on launcher for the pmct paper screener.
REM Runs python -m pmct, restarts it 5s after any exit (crash-resilient).
REM Config comes from .env in the project root (or code defaults).
cd /d "%~dp0.."
:loop
".venv\Scripts\python.exe" -m pmct >> "%~dp0..\pmct-service.log" 2>&1
echo [%date% %time%] pmct exited, restarting in 5s >> "%~dp0..\pmct-service.log"
timeout /t 5 /nobreak >nul
goto loop
