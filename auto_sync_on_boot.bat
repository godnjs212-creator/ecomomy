@echo off
chcp 65001 >nul
cd /d "%~dp0"

git remote get-url origin >nul 2>&1
if not errorlevel 1 (
    git pull --ff-only >nul 2>&1
    if not errorlevel 1 exit /b 0
)

python verify_agent.py >nul 2>&1
