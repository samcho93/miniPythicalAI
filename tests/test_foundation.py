"""0단계 기반 검증: 헬스체크, 마이그레이션 왕복, 모델-마이그레이션 일치, 시드 멱등성."""

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select

from factory_common.db import get_engine, session_factory
from factory_common.models import Base, Item
from tests.conftest import Stack, alembic_config, load_seed_module


def test_health_endpoints(stack: Stack) -> None:
    for client, name in ((stack.erp, "erp-api"), (stack.mes, "mes-api")):
        live = client.get("/health")
        assert live.status_code == 200
        assert live.json() == {"status": "ok", "service": name, "hw_mode": "sim"}
        assert client.get("/health/ready").json()["status"] == "ready"


def test_openapi_docs_available(stack: Stack) -> None:
    assert stack.erp.get("/api/erp/openapi.json").status_code == 200
    assert stack.mes.get("/api/mes/openapi.json").status_code == 200


def test_migration_matches_models(database: str) -> None:
    with get_engine().connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"모델과 마이그레이션이 다릅니다: {diff}"


def test_migration_is_reversible(database: str) -> None:
    command.downgrade(alembic_config(), "base")
    assert set(inspect(get_engine()).get_table_names()) <= {"alembic_version"}
    command.upgrade(alembic_config(), "head")
    assert "sales_order" in inspect(get_engine()).get_table_names()


def test_seed_is_idempotent(database: str) -> None:
    seed = load_seed_module().seed
    with session_factory()() as db:
        first = seed(db)
        second = seed(db)
        codes = db.scalars(select(Item.code).order_by(Item.code)).all()
    # 포장박스 1 + 색 5종 × (공작물 · 완제품), 수주 3건, 설비 4대 × 7 종
    assert first["item"] == 11 and first["order"] == 3 and first["equipment"] == 28
    assert all(v == 0 for v in second.values())
    assert "FG-BOX4-RED" in codes and "WP-RECT-BLU" in codes and "PK-BOX" in codes


def test_backend_serves_built_web_with_spa_fallback(tmp_path, database) -> None:  # type: ignore[no-untyped-def]
    """WEB_DIST 를 주면 같은 포트에서 화면 · 정적 파일 · API 를 함께 제공한다(로컬 단일 서버)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from factory_app.main import mount_web
    from factory_common.api import health_router

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (tmp_path / "assets" / "a.js").write_text("console.log(1)", encoding="utf-8")
    app = FastAPI()
    app.include_router(health_router("t"))
    mount_web(app, tmp_path)
    c = TestClient(app)
    assert c.get("/all").text == "<html>app</html>"
    assert c.get("/line").status_code == 200
    assert c.get("/assets/a.js").text == "console.log(1)"
    assert c.get("/health/ready").json()["status"] == "ready"
    assert c.get("/api/nope").status_code == 404
    assert c.get("/../secret").text == "<html>app</html>"  # 폴더 밖은 열지 않음
