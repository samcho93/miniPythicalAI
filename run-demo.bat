@echo off
chcp 65001 >nul
setlocal EnableExtensions
title 스마트 미니팩토리 - 정적 데모
cd /d "%~dp0web"

rem ============================================================
rem  정적 데모 (서버 없이, 웹사이트 배포본과 같음)
rem   - 브라우저 안의 데모 백엔드가 라인 시뮬레이션 · MES · ERP 를 처리
rem   - 데이터는 브라우저(localStorage)에만 저장, 화면 위 "데모 데이터 초기화" 로 되돌림
rem  필요: Node.js 20 이상
rem ============================================================

where npm >nul 2>nul || (echo [오류] Node.js 20 이상이 필요합니다: https://nodejs.org/ & goto :fail)
if not exist "node_modules" (
  echo [1/3] 웹 패키지를 설치합니다 ^(처음 한 번^)...
  call npm install --no-audit --no-fund || goto :fail
)
echo [2/3] 데모를 빌드합니다...
set "VITE_DEMO=1"
set "VITE_BASE=./"
call npm run build || goto :fail
copy /y dist\index.html dist\404.html >nul
if "%MINIFACTORY_NO_LAUNCH%"=="1" (echo [3/3] 점검 모드: 미리보기 서버는 건너뜁니다 & endlocal & exit /b 0)
echo [3/3] http://localhost:4173 에서 엽니다. 끄려면 이 창을 닫으세요.
call npx vite preview --port 4173 --open /all
endlocal
exit /b 0

:fail
echo.
echo 실행하지 못했습니다. 위의 메시지를 확인하세요.
pause
endlocal
exit /b 1
