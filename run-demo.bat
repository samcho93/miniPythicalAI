@echo off
chcp 65001 >nul
title 스마트 미니팩토리 - 정적 데모
cd /d "%~dp0"
rem ============================================================
rem  서버 없는 정적 데모(웹사이트와 같은 화면) - http://localhost:4173/all
rem  Node.js 가 없으면 .runtime\ 에 자동 설치합니다. 데이터는 이 브라우저에만 저장됩니다.
rem ============================================================
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\local-run.ps1" -Demo %*
if errorlevel 1 (
  echo.
  echo 실행 중 문제가 생겼습니다. 위 메시지를 확인하세요.
  pause
)
