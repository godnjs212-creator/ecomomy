@echo off
chcp 65001 >nul
cd /d "%~dp0"

git remote get-url origin >nul 2>&1
if not errorlevel 1 (
    python sync_git.py smart-pull --quiet >nul 2>&1
    if not errorlevel 1 exit /b 0
)

python verify_agent.py >nul 2>&1
python sync_git.py post >nul 2>&1
