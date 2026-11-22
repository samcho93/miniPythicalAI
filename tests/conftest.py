"""테스트 공통 픽스처.

테스트마다 임시 SQLite 파일에 Alembic 마이그레이션을 적용하고, ERP·MES 앱을
서로의 TestClient 로 연결합니다(실제 HTTP 대신 프로세스 내 호출).
"""

import importlib.util
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient

from factory_common.db import reset_engine, session_factory

ROOT = Path(__file__).resolve().parents[1]


def alembic_config() -> Config:
    return Config(str(ROOT / "db" / "alembic.ini"))


def load_seed_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("factory_seed", ROOT / "db" / "seed" / "seed.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class Stack:
    erp: TestClient
    mes: TestClient
    erp_app: FastAPI
    mes_app: FastAPI


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    monkeypatch.setenv("DATABASE_URL", url)
    # 실제로 등록한 AI 키(data/ai_key.bin)를 테스트가 쓰지 않게 — 외부 호출 없음
    monkeypatch.setenv("SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    reset_engine()
    command.upgrade(alembic_config(), "head")
    yield url
    reset_engine()


@pytest.fixture()
def stack(database: str) -> Iterator[Stack]:
    from erp_api.main import create_app as create_erp
    from mes_api.main import create_app as create_mes

    erp_app, mes_app = create_erp(), create_mes()
    with TestClient(erp_app) as erp, TestClient(mes_app) as mes:
        erp_app.state.peer = mes
        mes_app.state.peer = erp
        yield Stack(erp=erp, mes=mes, erp_app=erp_app, mes_app=mes_app)


@pytest.fixture()
def seeded(stack: Stack) -> Stack:
    with session_factory()() as db:
        load_seed_module().seed(db)
    return stack


@dataclass
class Plant:
    """통합 앱 + 수동 진행 런타임(시뮬레이터). client 하나로 모든 API 를 호출합니다."""

    client: TestClient
    app: FastAPI
    runtime: Any


@pytest.fixture()
def plant(database: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Plant]:
    from factory_app.main import create_app
    from factory_app.runtime import Runtime
    from factory_common.objstore import LocalObjectStore
    from factory_common.settings import get_settings

    monkeypatch.setenv("OBJECT_DIR", str(tmp_path / "objects"))
    monkeypatch.setenv("SIM_SEED", "7")
    # 테스트는 사용자 .env 와 무관하게: 시뮬레이터 설비는 켜자마자 운전(자동 기동 끔 동작은 별도 테스트)
    monkeypatch.setenv("SIM_AUTOSTART", "true")
    get_settings.cache_clear()
    with session_factory()() as db:
        load_seed_module().seed(db)
    app = create_app(start_runtime=False)
    store = LocalObjectStore(tmp_path / "objects")
    app.state.object_store = store
    with TestClient(app) as client:
        client.headers["X-Actor"] = "tester"
        app.state.peer = client
        # TestClient 는 httpx2 응답을 돌려줌(런타임 기본 피어는 httpx.Client) — 형태는 같음
        rt = Runtime(client, store=store,  # type: ignore[arg-type]
                     origin=datetime(2026, 11, 21, 0, 0, tzinfo=UTC))
        app.state.runtime = rt
        yield Plant(client=client, app=app, runtime=rt)
        rt.bus.close()
