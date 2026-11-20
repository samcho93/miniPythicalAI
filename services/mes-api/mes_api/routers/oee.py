"""OEE (가동률 × 성능 × 품질). 기준 시각은 라인 런타임 시각, 없으면 현재 시각."""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request

from factory_common.api import DbDep
from factory_common.kpi import oee as compute_oee
from factory_common.lineconfig import load_line_config

router = APIRouter(tags=["oee"])


def line_now(request: Request) -> datetime:
    rt = getattr(request.app.state, "runtime", None)
    now: datetime = rt.gateway.now() if rt is not None else datetime.now(UTC)
    return now


@router.get("/oee")
def oee(request: Request, db: DbDep, hours: float = 8.0) -> dict[str, Any]:
    cycle = float(load_line_config().get("ideal_cycle_s", 1.75))
    return compute_oee(db, line_now(request), min(max(hours, 0.01), 24 * 31), cycle)
