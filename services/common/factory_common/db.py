from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from factory_common.settings import get_settings

_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def _enable_sqlite_fk(dbapi_conn: Any, _record: Any) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA journal_mode=WAL")  # 게이트웨이 기록과 API 조회를 동시에
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


def as_utc(dt: datetime) -> datetime:
    """DB 에서 읽은 시각을 UTC aware 로 맞춥니다(SQLite 는 tz 정보 없이 돌려줌)."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def get_engine() -> Engine:
    global _engine, _factory
    if _engine is None:
        url = get_settings().database_url
        if url.startswith("sqlite"):
            _engine = create_engine(
                url, connect_args={"check_same_thread": False, "timeout": 15}
            )
            event.listen(_engine, "connect", _enable_sqlite_fk)
        else:
            _engine = create_engine(url, pool_pre_ping=True)
        # expire_on_commit=False: 서비스 간 호출 전에 트랜잭션을 닫아도 객체를 계속 쓸 수 있게 함
        _factory = sessionmaker(_engine, expire_on_commit=False)
    return _engine


def session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _factory is not None
    return _factory


def get_db() -> Iterator[Session]:
    """FastAPI 의존성: 요청당 세션 1개. 커밋은 엔드포인트가 명시적으로 수행합니다."""
    with session_factory()() as session:
        yield session


def reset_engine() -> None:
    """설정·엔진 캐시 초기화 (테스트용)."""
    global _engine, _factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _factory = None
    get_settings.cache_clear()
