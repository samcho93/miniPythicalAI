"""GET /api/dashboard/summary — 대시보드 집계."""

from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import func, select

from factory_common.api import DbDep
from factory_common.kpi import hourly, oee
from factory_common.lineconfig import load_line_config
from factory_common.models import Equipment, Shipment, WorkOrder
from mes_api.routers.oee import line_now
from pdm_api.routes import health, list_alert_rows

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/summary")
def summary(request: Request, db: DbDep, hours: float = 8.0, bucket_min: int = 60
            ) -> dict[str, Any]:
    cfg = load_line_config()
    now = line_now(request)
    rt = getattr(request.app.state, "runtime", None)
    k = oee(db, now, hours, float(cfg.get("ideal_cycle_s", 1.75)))
    wo_counts: dict[str, int] = {s: n for s, n in db.execute(
        select(WorkOrder.status, func.count()).group_by(WorkOrder.status))}
    active = db.execute(select(func.sum(WorkOrder.target_qty), func.sum(WorkOrder.good_qty))
                        .where(WorkOrder.status.in_(("WAITING", "RUNNING", "COMPLETED")))).one()
    ship_counts: dict[str, int] = {s: n for s, n in db.execute(
        select(Shipment.status, func.count()).group_by(Shipment.status))}
    snap = rt.gateway.snapshot() if rt is not None else None
    pdm_health = {h["equipment_code"]: h for h in health(request, db)}
    equipment = []
    for eq in db.scalars(select(Equipment).where(Equipment.code.in_(
            ("CONV-01", "DELTA-01", "UR3-01", "AIR-01", "CAM-A", "CAM-B"))).order_by(Equipment.id)):
        h = pdm_health.get(eq.code)
        equipment.append({"code": eq.code, "name": eq.name, "state": eq.state,
                          "health": h["health"] if h else None,
                          "pdm_level": h["level"] if h else "NORMAL"})
    good, defect = k["good_pieces"], k["defect_pieces"]
    return {
        "ts": now.isoformat(),
        "line": {"state": snap.line.state if snap else "IDLE",
                 "hw_mode": snap.hw_mode if snap else "sim",
                 "error_text": snap.line.error_text if snap else ""},
        "kpi": {"oee": k["oee"], "availability": k["availability"],
                "performance": k["performance"], "quality": k["quality"],
                "produced_boxes": int(active[1] or 0), "planned_boxes": int(active[0] or 0),
                "defect_rate": round(defect / (good + defect), 4) if good + defect else 0.0,
                "window_hours": hours},
        "hourly": hourly(db, now, min(max(bucket_min, 1), 24 * 60)),
        "work_orders": {"waiting": wo_counts.get("WAITING", 0),
                        "running": wo_counts.get("RUNNING", 0),
                        "completed": wo_counts.get("COMPLETED", 0),
                        "aborted": wo_counts.get("ABORTED", 0)},
        "logistics": {
            "box_count": snap.line.counters.box_count if snap else 0,
            "box_capacity": cfg.box_capacity,
            "crate_count": snap.line.counters.crate_count if snap else 0,
            "crate_capacity": cfg.crate_capacity,
            "crates_shipped": snap.line.counters.crates_shipped if snap else 0,
            "shipments_pending": ship_counts.get("PENDING", 0),
            "shipments_confirmed": ship_counts.get("CONFIRMED", 0),
        },
        "equipment": equipment,
        "alerts": [a for a in list_alert_rows(db, None, 20) if a["status"] != "CLOSED"],
    }
