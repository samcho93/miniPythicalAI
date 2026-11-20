"""FastAPI 공용 의존성·헬퍼 (세션, 요청자, 상대 서비스 클라이언트, 감사 로그, 헬스체크)."""

from typing import Annotated, Any
from urllib.parse import unquote
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from factory_common.db import get_db
from factory_common.models import AuditLog
from factory_common.settings import get_settings


def decode_actor(raw: str | None) -> str:
    """X-Actor 헤더 값(웹은 한글 이름을 URL 인코딩해 보냄)을 디코딩합니다. 없으면 빈 문자열."""
    return unquote(raw or "").strip()[:80]


def get_actor(x_actor: Annotated[str | None, Header()] = None) -> str:
    """요청자 식별. 인증 방식(12장 9번)이 확정되기 전까지 X-Actor 헤더를 사용합니다."""
    return decode_actor(x_actor) or "anonymous"


def get_peer(request: Request) -> httpx.Client:
    """상대 서비스 HTTP 클라이언트 (app.state.peer, 테스트에서 교체 가능)."""
    peer: httpx.Client = request.app.state.peer
    return peer


DbDep = Annotated[Session, Depends(get_db)]
ActorDep = Annotated[str, Depends(get_actor)]
PeerDep = Annotated[httpx.Client, Depends(get_peer)]


def write_audit(
    db: Session, service: str, actor: str, action: str, target: str, params: dict[str, Any]
) -> None:
    """모든 변경·명령 API 는 요청자·시각·파라미터를 audit_log 에 남깁니다."""
    db.add(AuditLog(service=service, actor=actor, action=action, target=target, params=params))


def tmp_no() -> str:
    """ID 확정 전 임시 문서번호 (flush 후 final_no 로 교체)."""
    return f"TMP-{uuid4().hex}"


def final_no(prefix: str, id_: int) -> str:
    return f"{prefix}-{id_:06d}"


def health_router(service: str) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health")
    def live() -> dict[str, str]:
        return {"status": "ok", "service": service, "hw_mode": get_settings().hw_mode}

    @router.get("/health/ready")
    def ready(db: DbDep) -> dict[str, str]:
        try:
            db.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            raise HTTPException(503, "DB 연결 실패") from exc
        return {"status": "ready", "service": service}

    return router
