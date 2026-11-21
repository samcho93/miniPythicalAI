@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
title 스마트 미니팩토리 - 실행
cd /d "%~dp0"

rem ============================================================
rem  스마트 미니팩토리 로컬 실행 (Docker 없이)
rem   - 백엔드: 통합 API + 시뮬레이터 (SQLite, 내부 버스, 로컬 폴더 저장)
rem   - 웹:     Vite 개발 서버 http://localhost:5173
rem  처음 실행 시 가상환경·패키지 설치에 몇 분 걸립니다.
rem  사용법: run.bat [포트]   (기본 8000, 사용 중이면 8100 부터 빈 포트)
rem ============================================================

where python >nul 2>nul || (echo [오류] Python 3.11 이상이 필요합니다: https://www.python.org/downloads/ & goto :fail)
where npm >nul 2>nul || (echo [오류] Node.js 20 이상이 필요합니다: https://nodejs.org/ & goto :fail)

rem --- 1) 파이썬 가상환경과 패키지 ------------------------------------------
if not exist ".venv\Scripts\python.exe" (
  echo [1/5] 파이썬 가상환경을 만듭니다...
  python -m venv .venv || goto :fail
  del /q ".venv\.installed" 2>nul
)
if not exist ".venv\.installed" (
  echo [1/5] 파이썬 패키지를 설치합니다 ^(처음 한 번^)...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements-dev.txt || goto :fail
  echo ok> ".venv\.installed"
) else (
  echo [1/5] 파이썬 패키지: 설치되어 있음
)

rem --- 2) 웹 패키지 ----------------------------------------------------------
if not exist "web\node_modules" (
  echo [2/5] 웹 패키지를 설치합니다 ^(처음 한 번^)...
  pushd web
  call npm install --no-audit --no-fund || (popd & goto :fail)
  popd
) else (
  echo [2/5] 웹 패키지: 설치되어 있음
)

rem --- 3) DB 마이그레이션 + 시드 (여러 번 실행해도 안전) ----------------------
echo [3/5] DB 를 준비합니다 ^(factory_dev.db^)...
".venv\Scripts\python.exe" -m alembic -c db/alembic.ini upgrade head || goto :fail
set PYTHONIOENCODING=utf-8
".venv\Scripts\python.exe" db\seed\seed.py || goto :fail

rem --- 4) 포트 선택 ----------------------------------------------------------
set "PORT=%~1"
if "%PORT%"=="" set "PORT=8000"
call :port_free %PORT% || (
  set "PORT=8100"
  for /l %%p in (8100,1,8120) do (
    call :port_free %%p && (set "PORT=%%p" & goto :port_ok)
  )
  echo [오류] 8100~8120 에 빈 포트가 없습니다. & goto :fail
)
:port_ok
echo [4/5] 백엔드 포트: %PORT%

rem --- 5) 실행: 백엔드 · 웹을 각각 새 창으로 ---------------------------------
if "%MINIFACTORY_NO_LAUNCH%"=="1" (echo [5/5] 점검 모드: 실행은 건너뜁니다 ^(포트 %PORT%^) & endlocal & exit /b 0)
echo [5/5] 백엔드와 웹을 새 창에서 실행합니다. 끄려면 두 창을 닫으세요.
set "HW_MODE=sim"
set "SIM_AUTOSTART=true"
start "미니팩토리 백엔드 (포트 %PORT%)" cmd /k ""%~dp0.venv\Scripts\python.exe" -m uvicorn factory_app.main:app --host 127.0.0.1 --port %PORT%"
start "미니팩토리 웹 (5173)" /d "%~dp0web" cmd /k "set "VITE_API_TARGET=http://127.0.0.1:%PORT%" && npm run dev"

echo 서버가 뜰 때까지 기다립니다...
for /l %%i in (1,1,60) do (
  powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:%PORT%/health/ready | Out-Null; exit 0 } catch { exit 1 }" >nul 2>nul && goto :ready
  timeout /t 1 /nobreak >nul
)
echo [경고] 백엔드 응답을 기다리다 시간이 지났습니다. 백엔드 창의 메시지를 확인하세요.
:ready
timeout /t 3 /nobreak >nul
start "" http://localhost:5173/all
echo.
echo  웹 화면     http://localhost:5173  (/dashboard /erp /mes /line /all)
echo  API 문서    http://127.0.0.1:%PORT%/docs
echo  라인은 자동 기동됩니다(SIM_AUTOSTART). 시뮬레이터 패널은 /line 오른쪽에 있습니다.
echo.
endlocal
exit /b 0

:port_free
netstat -ano | findstr /r /c:":%~1 .*LISTENING" >nul && exit /b 1
exit /b 0

:fail
echo.
echo 실행하지 못했습니다. 위의 메시지를 확인하세요.
pause
endlocal
exit /b 1
