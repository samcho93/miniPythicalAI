# 스마트 미니팩토리 통합 플랫폼

ERP · MES · 미니공장 라인(3D 디지털트윈) · 대시보드와 미니공장(MELSEC PLC + UR3 + Delta + 비전)을
연결하는 교육·실습용 플랫폼입니다. 기준 문서는 [CLAUDE.md](CLAUDE.md) 입니다.

**현재 진행**: 0단계(골격)·1단계(DB + ERP/MES API) 완료. 웹 화면·시뮬레이터는 아직 없습니다.

## 빠른 시작 — Docker 없이 (SQLite)

```bash
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
alembic -c db/alembic.ini upgrade head
python db/seed/seed.py
uvicorn erp_api.main:app --port 8001     # 터미널 1
uvicorn mes_api.main:app --port 8002     # 터미널 2
```

- ERP API 문서: http://localhost:8001/api/erp/docs
- MES API 문서: http://localhost:8002/api/mes/docs
- `DATABASE_URL` 을 지정하지 않으면 `factory_dev.db`(SQLite) 를 사용합니다.

## 전체 스택 — Docker Compose (PostgreSQL + TimescaleDB, MQTT, MinIO)

```bash
copy .env.example .env    # 비밀번호를 채운 뒤
make up                   # 기동 + 헬스체크 대기 (마이그레이션 자동 적용)
make seed
make down
```

> Compose 구성은 작성 환경에 Docker 가 없어 **실행 미검증**입니다(YAML 문법만 확인).

## 개발 명령

| 명령 | 내용 |
|---|---|
| `make test` | 단위·통합 테스트 (SQLite, Docker 불필요) |
| `make e2e` | 주문→생산→출고 e2e |
| `make lint` | ruff + mypy |
| `make migrate` / `make seed` | 컨테이너에서 마이그레이션·시드 |
| `make migrate-local` / `make seed-local` | 로컬(SQLite)에서 마이그레이션·시드 |

## 구조

```
config/      라인 설정 (line.yaml)
services/    common(공용 모델·계약), erp-api, mes-api   ← 이후 line-api, pdm-api, simulator ...
db/          Alembic 마이그레이션, 시드, schema.md
docs/        interfaces.md (서비스 간 계약)
tests/       pytest (API 수준 e2e 포함)
```
