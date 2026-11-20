from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, MetaData, String, text
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedColumn, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


def now_col(index: bool = False) -> MappedColumn[datetime]:
    """서버 시각 기본값 컬럼 (PostgreSQL·SQLite 공통)."""
    return mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), index=index
    )


class AuditLog(Base):
    """명령·변경 API 감사 로그 (요청자·시각·파라미터)."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = now_col(index=True)
    service: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(80), index=True)
    action: Mapped[str] = mapped_column(String(80))
    target: Mapped[str] = mapped_column(String(120))
    params: Mapped[dict[str, Any]] = mapped_column(JSON)
