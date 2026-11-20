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
    assert first["item"] == 3 and first["order"] == 1
    assert all(v == 0 for v in second.values())
    assert codes == ["FG-BOX4", "PK-BOX", "WP-RECT"]
