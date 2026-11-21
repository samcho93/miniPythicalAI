@echo off
chcp 65001 >nul
title 스마트 미니팩토리
cd /d "%~dp0"
rem ============================================================
rem  스마트 미니팩토리 - 로컬 PC 에서 전체 기능 실행
rem   * Python / Node.js 가 없으면 .runtime\ 에 자동 설치(관리자 권한 불필요)
rem   * http://localhost:9845 (사용 중이면 9846~9865) 한 포트에서 API + 화면 + 시뮬레이터, 데이터는 data\ 폴더
rem   * 끄려면 이 창에서 Ctrl+C
rem  사용: run.bat [포트] [-Lan] [-Rebuild] [-NoLaunch]
rem ============================================================
set "ARGS=%*"
if not "%~1"=="" (
  echo %~1| findstr /r "^[0-9][0-9]*$" >nul && set "ARGS=-Port %*"
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\local-run.ps1" %ARGS%
if errorlevel 1 (
  echo.
  echo 실행 중 문제가 생겼습니다. 위 메시지를 확인하세요.
  pause
)
