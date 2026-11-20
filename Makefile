# 스마트 미니팩토리 — 자주 쓰는 명령
# Docker 명령은 .env 가 필요합니다 (.env.example 복사).
PY ?= python

.PHONY: up down sim migrate seed test e2e lint install migrate-local seed-local dev-erp dev-mes

up:            ## 전체 스택 기동 (헬스체크 통과까지 대기)
	docker compose up -d --build --wait

down:          ## 전체 스택 종료
	docker compose down

sim:           ## 시뮬레이터 포함 기동 (3단계에서 simulator 서비스 추가 예정)
	docker compose --profile sim up -d --build --wait

migrate:       ## DB 마이그레이션 (컨테이너)
	docker compose run --rm migrate

seed:          ## 시드 데이터 (컨테이너)
	docker compose run --rm erp-api python db/seed/seed.py

test:          ## 단위·통합 테스트 (SQLite, Docker 불필요)
	$(PY) -m pytest

e2e:           ## e2e 테스트
	$(PY) -m pytest -m e2e

lint:          ## ruff + mypy (web 추가 후 eslint 포함 예정)
	$(PY) -m ruff check .
	$(PY) -m mypy

# --- Docker 없이 로컬 실행 (SQLite 파일 factory_dev.db 사용) ---------------
install:
	$(PY) -m pip install -r requirements-dev.txt

migrate-local:
	$(PY) -m alembic -c db/alembic.ini upgrade head

seed-local:
	$(PY) db/seed/seed.py

dev-erp:
	$(PY) -m uvicorn erp_api.main:app --port 8001 --reload

dev-mes:
	$(PY) -m uvicorn mes_api.main:app --port 8002 --reload
