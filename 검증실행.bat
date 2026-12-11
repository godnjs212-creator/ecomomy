@echo off
chcp 65001 >nul
echo.
echo ========================================================
echo   박종훈 지식한방 · 강의 검증 에이전트 및 대시보드
echo ========================================================
echo.
cd /d "%~dp0"

echo [1단계] 필수 패키지 및 클라우드 이력 확인 중...
python -c "import yfinance, requests" >nul 2>&1
if errorlevel 1 (
    echo   패키지를 설치합니다...
    pip install -r requirements.txt -q
) else (
    echo   패키지 확인 완료.
)
python sync_git.py pre

echo.
echo [2단계] 최신 시장 데이터 기반 강의 검증 실행 중...
python verify_agent.py %*

python sync_git.py post

echo.
echo [4단계] 모니터링 대시보드 열기...
start "" "dashboard.html"

echo.
echo ========================================================
echo   검증 및 클라우드 동기화 완료!
echo ========================================================
echo.
pause
