@echo off
title ZECHER - ZEC Trading Bot
cd /d "%~dp0"

:loop
python run.py
if %errorlevel% equ 0 goto end

echo.
echo  The bot stopped unexpectedly. Restarting in 5 seconds...
echo  (Close this window to stop it for good.)
timeout /t 5 /nobreak >nul
goto loop

:end
echo.
echo  Bot shut down normally. You can close this window.
pause
