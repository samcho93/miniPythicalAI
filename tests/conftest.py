"""테스트 공통 픽스처.

테스트마다 임시 SQLite 파일에 Alembic 마이그레이션을 적용하고, ERP·MES 앱을
서로의 TestClient 로 연결합니다(실제 HTTP 대신 프로세스 내 호출).
"""

import importlib.util
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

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
