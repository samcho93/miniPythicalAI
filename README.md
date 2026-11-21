# 스마트 미니팩토리 통합 플랫폼

ERP · MES · 미니공장 라인(3D 디지털트윈) · 대시보드와 미니공장(MELSEC PLC + UR3 + Delta + 비전)을
연결하는 교육·실습용 플랫폼입니다. 기준 문서는 [CLAUDE.md](CLAUDE.md) 입니다.
**하드웨어 없이 시뮬레이터로 전체 흐름(주문 → 생산 → 출고 → ERP, 예지보전 알람 → 정비 오더)이 돌아갑니다.**

> 실제 장비(PLC·UR3·델타·카메라)와의 연동은 **미검증**입니다. 시뮬레이터에서 확인한 항목은 "시뮬레이션 검증"입니다.

## 배포

| 대상 | 주소 | 내용 |
|---|---|---|
| GitHub Pages 정적 데모 | https://samcho93.github.io/miniPythicalAI/ | 서버 없이 **브라우저 안의 데모 백엔드**(`web/src/demo/`)가 라인 시뮬레이션 · MES 실적 · LOT · ERP 출고를 처리. 데이터는 그 브라우저에만 저장(화면 위 "데모 데이터 초기화"). 예지보전 학습·고장 주입·라인 명령은 전체 기능에서만. **사이트는 공개**(저장소는 비공개) |
| SamStudy 강의 사이트 | https://irodmas.com/minipythicalai/ (허브 카드: Robotics · KOPO 로봇) | 위 Pages 데모를 SamStudy(irodmas.com)가 프록시(`remote: ["/"]`). 데모는 상대 경로로 빌드해 두 주소에서 함께 동작. 공개·무료/유료 설정은 irodmas.com 관리자 강좌 탭 |
| 전체 기능 | 서버에서 `make up` (Docker Compose) | ERP·MES·라인 API·시뮬레이터·DB 전부. 서버(강의실/클라우드)는 CLAUDE.md 12장 10번 결정 사항 |

`main` 에 `web/` 변경을 푸시하면 `.github/workflows/pages.yml` 이 데모를 다시 배포합니다.

## 바로 실행 (Windows)

| 파일 | 하는 일 | 필요 |
|---|---|---|
| `run.bat` | 처음엔 가상환경·패키지 설치 → DB 준비 → 백엔드·웹을 새 창으로 실행 → 브라우저로 `/all` 열기. 라인은 자동 기동 | Python 3.11+, Node.js 20+ |
| `run-demo.bat` | 웹사이트와 같은 정적 데모를 빌드해 http://localhost:4173 에서 열기(서버 없음) | Node.js 20+ |

- `run.bat 8200` 처럼 백엔드 포트를 줄 수 있습니다. 8000 이 사용 중이면 8100~8120 중 빈 포트를 고릅니다.
- 끄려면 열린 백엔드 · 웹 창을 닫습니다.

## 빠른 시작 — Docker 없이 (SQLite, 내부 버스, 로컬 폴더 저장)

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
alembic -c db/alembic.ini upgrade head
python db/seed/seed.py
uvicorn factory_app.main:app --port 8000          # 터미널 1: 통합 백엔드 + 시뮬레이터
cd web && npm install && npm run dev              # 터미널 2: 웹 (http://localhost:5173)
```

- 화면: `/dashboard` `/erp` `/mes` `/line` `/all` (각 화면 `?embed=1`, 라인 `?quality=low`, 백엔드 없이 3D 보기 `/line?mock=1`)
- API 문서: http://127.0.0.1:8000/docs
- 라인 시작: `/line` 의 **기동** 버튼(확인 대화상자) 또는 `.env` 에 `SIM_AUTOSTART=true`
- 포트 8000 이 사용 중이면 `.env` 에 `PORT=8100`, `web/.env.local` 에 `VITE_API_TARGET=http://127.0.0.1:8100` (BOM 없는 UTF-8)

## 전체 스택 — Docker Compose (TimescaleDB, Mosquitto, MinIO, app, web)

```bash
copy .env.example .env    # 비밀번호를 채운 뒤
make up                   # 웹: http://localhost:8080, API: http://localhost:8000
make down
```

> Compose 구성은 작성 환경에 Docker 가 없어 **실행 미검증**입니다(`docker compose config` 문법 검사는 CI 에 포함).

## 개발 명령

| 명령 | 내용 |
|---|---|
| `make test` | pytest(파이썬 전체) + Vitest(웹) |
| `make e2e` | 시뮬레이터 기반 e2e (주문→생산→출고→ERP, 고장 주입→알람→정비) |
| `make lint` | ruff + mypy + eslint/prettier |
| `make gen-data` | 예지보전 학습 데이터 빠른 생성 + 학습 |
| `make plc-csv` | `config/plc_map.yaml` → `plc/*.csv` |
| `cd web && npm run e2e` / `npm run perf` | Playwright 스크린샷 / 3D 렌더 fps 측정 |

## 구조

```
config/      line.yaml(배치·용량·가정값), plc_map.yaml(PLC 디바이스 맵, 단일 진실 원천), calibration/
services/
  common/          factory_common: 설정, DB 모델, 스냅샷 계약, 버스, KPI
  erp-api/ mes-api/ line-api/ pdm-api/   API 라우터 (독립 실행도 가능: erp/mes)
  simulator/       공장 시뮬레이터(PLC 시퀀스, 델타·UR3, 센서·고장 주입, 합성 카메라, MC 서버)
  vision-service/  피킹 검출, 트래킹, 보정, 예지보전 비전
  edge-gateway/    어댑터(sim/MC/real) + 게이트웨이(픽 스케줄링, LOT 흐름, 발행)
  ai-service/      특징 추출, 데이터셋, 학습, 추론·알람
  app/             통합 백엔드(factory_app): 런타임, 레코더, MES 연동, 대시보드
web/         React + TS + Vite, 3D 트윈(src/twin)
db/          Alembic 마이그레이션, 시드, schema.md
plc/         래더 설계 명세, ST, I/O·라벨 CSV
robots/      UR3 동작 명세·URScript 예시, 델타 동작 명세
docs/        interfaces, web_api_contract, calibration, commissioning, scenarios
tests/       pytest (단위·통합·e2e)
```
