@echo off
title Kahoot Auto Answerer (fallback bot)
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  echo [!] python not found on PATH. Install Python 3 from https://www.python.org/downloads/ and re-run.
  pause
  exit /b 1
)

echo [*] installing deps if needed...
python -m pip install -q -r requirements.txt

set /p PIN=Game PIN:
if "%PIN%"=="" ( echo [!] no PIN given. & pause & exit /b 1 )

set /p NAME=Player name [auto]:
set /p MODE=Mode correct/random [correct]:
if "%MODE%"=="" set MODE=correct
set /p DELAY=Delay seconds 0-1.5 [0.25]:
if "%DELAY%"=="" set DELAY=0.25
set /p QUIZID=Quiz ID or host lobby URL [blank=auto-resolve]:

set ARGS=%PIN%
if not "%NAME%"=="" set ARGS=%ARGS% "%NAME%"
set ARGS=%ARGS% --mode %MODE% --delay %DELAY%
if not "%QUIZID%"=="" set ARGS=%ARGS% --quiz-id "%QUIZID%"

echo [*] joining pin %PIN%  mode=%MODE% delay=%DELAY%s
python kahoot_auto.py %ARGS%
pause
