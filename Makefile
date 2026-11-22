# 스마트 미니팩토리 — 자주 쓰는 명령
# Docker 명령은 .env 가 필요합니다 (.env.example 복사).
PY ?= python

.PHONY: up down sim split migrate seed test e2e lint install migrate-local seed-local \
        dev web-dev gen-data plc-csv perf cad

up:            ## 전체 스택 기동 (헬스체크 통과까지 대기). 웹: http://localhost:8080
	docker compose up -d --build --wait

down:          ## 전체 스택 종료
	docker compose down

sim:           ## 시뮬레이터 자동 기동 상태로 전체 스택 기동
	SIM_AUTOSTART=true docker compose up -d --build --wait

split:         ## ERP·MES 를 별도 컨테이너로도 기동
	docker compose --profile split up -d --build --wait

migrate:       ## DB 마이그레이션 + 시드 (컨테이너)
	docker compose run --rm migrate

seed:          ## 시드 데이터 (컨테이너)
	docker compose run --rm app python db/seed/seed.py

test:          ## 단위·통합·e2e 테스트 (SQLite, Docker 불필요)
	$(PY) -m pytest
	cd web && npm run test

e2e:           ## 시뮬레이터 기반 e2e (주문→생산→출고→ERP, 예지보전)
	$(PY) -m pytest -m e2e tests/test_line_e2e.py tests/test_pdm_pipeline.py tests/test_order_to_shipment.py

cad:           ## 설비 1대 CAD: 3D 트윈 형상 추출 → STEP · DXF(외형도 · 배치도) · 부품 CSV → docs/cad/ (requirements-cad.txt)
	$(PY) scripts/export_cad.py --refresh --png

lint:          ## ruff + mypy + eslint/prettier
	$(PY) -m ruff check .
	$(PY) -m mypy
	cd web && npm run lint

# --- Docker 없이 로컬 실행 (SQLite 파일 factory_dev.db) ------------------------
install:
	$(PY) -m pip install -r requirements-dev.txt
	cd web && npm ci

migrate-local:
	$(PY) -m alembic -c db/alembic.ini upgrade head

seed-local:
	$(PY) db/seed/seed.py

dev:           ## 통합 백엔드 (http://127.0.0.1:8000, API 문서 /docs)
	$(PY) -m uvicorn factory_app.main:app --port 8000

web-dev:       ## 웹 개발 서버 (http://localhost:5173, /api → 8000 프록시)
	cd web && npm run dev

gen-data:      ## 예지보전 학습 데이터 빠른 생성 + 학습 (서버와 다른 DB 사용 권장)
	$(PY) scripts/generate_pdm_data.py --minutes 20 --faults --train

plc-csv:       ## config/plc_map.yaml → plc/*.csv 재생성
	$(PY) plc/tools/gen_from_map.py

perf:          ## 3D 렌더 성능 측정 (web 개발 서버 실행 중)
	cd web && npm run perf
