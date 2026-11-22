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

## 바로 실행 (Windows) — 로컬 PC 에서 전체 기능

| 파일 | 하는 일 |
|---|---|
| `run.bat` | **전체 기능**. Python · Node.js 가 없으면 `.runtime\` 에 포터블로 자동 설치(관리자 권한 · 시스템 등록 없음) → 패키지 설치 → 웹 빌드 → DB 준비 → **한 포트(기본 http://localhost:9845, 사용 중이면 9846~9865, `run.bat 9900` 처럼 지정 가능)** 에서 API + 화면 + 시뮬레이터 실행 → 브라우저로 `/site`(현장 2분할). 끄려면 창에서 Ctrl+C |
| `run-demo.bat` | 웹사이트와 같은 정적 데모(서버 없음) http://localhost:4173 |

- 처음 실행은 내려받기 · 설치로 몇 분 걸리고, 다음부터는 바뀐 것만 다시 설치 · 빌드합니다.
- **모든 데이터는 이 PC 의 `data\` 폴더**: `dataactory.db`(ERP · MES · 시계열 · 예지보전 · 정비 권고), `data\objects\`(진동 파형 · 비전 이미지 · 모델 파일). 백업은 이 폴더를 복사하면 됩니다.
- 옵션: `run.bat 8200`(포트), `run.bat -Lan`(같은 네트워크의 다른 PC 에서 접속), `run.bat -Rebuild`(화면 다시 빌드)
- 자동 설치 출처: Python = NuGet 공식 `python` 패키지(PSF 서명 확인), Node.js = nodejs.org 공식 zip(SHA256 · 서명 확인)
- 설정은 `.env`(없으면 기본값). AI(Claude)를 켜려면 화면의 🔑 키 파일 올리기(권장, 암호화 보관) 또는 `.env` 에 `LLM_PROVIDER=anthropic` 과 `ANTHROPIC_API_KEY`

## 이번 확장 기능 요약

| 기능 | 위치 · 설정 |
|---|---|
| 3D 라인: MPS 실습 작업대(아래 캐비닛 PC · PLC 제어반, 위 컨베이어 · 델타 · UR3 · 조작반 · 경광등 · HMI) | `/line`, `config/line.yaml` `workbench` |
| UR3 = URDF + 공식 메시(ros-industrial `ur_description`, BSD) | `web/public/models/ur3/` (`NOTICE.md`) |
| 공급 컨베이어 무정지 · 박스 동시 교체(만재 → UR, 빈 박스 → 적재 위치) | PLC 시퀀스 `plc/st/main_sequence.st` |
| 실사형 합성 카메라 영상(벨트 질감 · 조명 감광 · 그림자 · 잡음) | 카메라 A/B PiP |
| 예지보전 카메라 용도 선택: 벨트 사행 · 흡착 패드 · 벨트 마모 · 모터 열화상 | `camera_b.purposes` |
| 무작위 유지보수 포인트(서서히 진행되는 열화) → 라벨 DB → 정비 오더 완료 시 해소 | `maintenance_sim`, `/sim/maintenance-plan` |
| LLM 정비 권고(기본 규칙 기반, Claude 연결 준비) · 입력 컨텍스트 API | `/api/pdm/llm/*`, MES → 정비 탭 |
| 2분할 화면(현장 · 운영) 방향 · 크기 · 자리 바꾸기 | `/site` · `/ops` 위 도구 막대, 경계선 드래그 |
| 예지보전 대시보드(날짜 × 설비) · DB 탐색 · 학습용 CSV · **AI 로 분석하기**(기록 · 메모) | `/pdm` |
| 가상 고장 시뮬레이터: 설비별 무작위(블라인드) 고장 · 가상 스위치 · 이력 공개 | `/fault-sim` |
| ERP · MES **AI 도우미**(오른쪽 아래), **AI 로 생산계획 구성하기**(챗봇 → 계획서 초안 · 설비 배정 → 사람이 확정 · 생산 시작) | `/erp` `/mes`, `/ai-plan` |
| AI 키: 키 파일을 화면에서 올리면 이 PC 의 플랫폼 전체가 Claude 사용(DPAPI 암호화 보관, 없으면 규칙 기반) | 도우미 · `/ai-plan` · `/pdm` 의 🔑 |
| 3D 조작반 클릭(기동 · 정지 · 리셋 · 비상정지, 확인 + 감사 로그), HMI 에 카메라 A/B 영상, UR 2지 그리퍼 | `/line` |
| 설비 1대 CAD: 3D 트윈 형상 그대로 STEP(조립품) · DXF(외형도 · 배치도) · 부품 목록 | `make cad` → `docs/cad/` |
| **기업형 ERP → MES 흐름**: 예시 파일(ERP 기준정보 · 수주, MES 라우팅 · 작업장 · 근무 · 검사) 가져오기 → 생산계획 →
  생산오더(자재 가용성 · 예약, 부족 시 구매) → MES 작업지시 · 공정 · 검사 LOT → 실적 확인(자재 출고 · 완제품 입고) → TECO → 출고 |
  ERP 「데이터 가져오기 · 생산오더」, MES 「생산오더 · 공정 · 기준정보」, `docs/samples/` |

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

- 화면: 현장 `/dashboard` `/line` `/pdm` `/fault-sim` `/site`(2분할), 운영 `/erp` `/mes` `/ai-plan` `/ops`(2분할) (각 화면 `?embed=1`, 라인 `?quality=low`, 백엔드 없이 3D 보기 `/line?mock=1`)
- API 문서: http://127.0.0.1:8000/docs
- 라인 시작: 기본은 **생산계획 따라 기동**(ERP 생산계획서 → 확정 → 생산 시작 → 배정된 설비만 기동, 끝나면 대기).
  실습용 수동 운전은 `/line` 의 **기동** 버튼(확인 대화상자). 켜자마자 돌리려면 `.env` 에 `SIM_AUTOSTART=true`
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
