@echo off
chcp 65001 >nul
echo.
echo ========================================================
echo   컴퓨터 켤 때(로그인 시) 자동 업데이트 등록
echo ========================================================
echo.
cd /d "%~dp0"

schtasks /create /sc ONLOGON /delay 0001:00 /tn "박종훈_지식한방_자동업데이트" /tr "\"%~dp0auto_sync_on_boot.bat\"" /f
if errorlevel 1 (
    echo [오류] 작업 스케줄러 등록에 실패했습니다. 관리자 권한으로 실행해 보세요.
) else (
    echo.
    echo [완료] 이제 컴퓨터를 켜고 로그인할 때마다 1분 후 자동으로
    echo        클라우드 최신 결과를 받아오거나(연결 시) 로컬 검증을 갱신합니다.
    echo.
    echo        해제하려면: schtasks /delete /tn "박종훈_지식한방_자동업데이트" /f
)
echo.
pause
