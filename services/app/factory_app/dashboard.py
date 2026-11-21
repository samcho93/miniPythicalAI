"""GET /api/dashboard/summary — 대시보드 집계(공장 전체 + 설비별 + ERP · MES 요구사항)."""

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Request
from sqlalchemy import func, select

from erp_api.routers.materials import summary as erp_summary
from factory_common.api import DbDep
from factory_common.cells import (
    COLORS,
    MAX_CELLS,
    cell_line_id,
    cell_of,
    color_of_item,
    eq_code,
    equipment_name,
)
from factory_common.kpi import hourly, oee
from factory_common.lineconfig import load_line_config
from factory_common.models import (
    Equipment,
    Item,
    MaintenanceOrder,
    ProductionSchedule,
    QualityRecord,
    Shipment,
    WorkOrder,
)
from mes_api.routers.oee import line_now
from pdm_api.routes import health, list_alert_rows

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])
HEALTH_ROLES = ("CONV", "DELTA", "UR3", "AIR", "CAMA", "CAMB")


@router.get("/summary")
def summary(request: Request, db: DbDep, hours: float = 8.0, bucket_min: int = 60
            ) -> dict[str, Any]:
    cfg = load_line_config()
    now = line_now(request)
    rt = getattr(request.app.state, "runtime", None)
    cycle = float(cfg.get("ideal_cycle_s", 1.75))
    active = sorted(rt.cells) if rt is not None else [1]
    line_ids = [cell_line_id(n) for n in active]
    k = oee(db, now, hours, cycle, line_ids=line_ids)
    items = {i.id: i for i in db.scalars(select(Item))}

    # 작업지시 · 물류
    wo_counts: dict[str, int] = {s: n for s, n in db.execute(
        select(WorkOrder.status, func.count()).group_by(WorkOrder.status))}
    wo_sum = db.execute(select(func.sum(WorkOrder.target_qty), func.sum(WorkOrder.good_qty))
                        .where(WorkOrder.status.in_(("WAITING", "RUNNING", "COMPLETED")))).one()
    ship_counts: dict[str, int] = {s: n for s, n in db.execute(
        select(Shipment.status, func.count()).group_by(Shipment.status))}

    # 설비별
    pdm_health = {h["equipment_code"]: h for h in health(request, db)}
    running = {w.cell_no: w for w in db.scalars(select(WorkOrder).where(
        WorkOrder.status == "RUNNING", WorkOrder.cell_no.is_not(None)))}
    waiting = dict(db.execute(select(WorkOrder.cell_no, func.count()).where(
        WorkOrder.status == "WAITING").group_by(WorkOrder.cell_no)).all())
    cells: list[dict[str, Any]] = []
    shipped = 0
    snaps = {c.cell_no: c for c in rt.factory_snapshot().cells} if rt is not None else {}
    for no in range(1, MAX_CELLS + 1):
        snap = snaps.get(no)
        wo = running.get(no)
        item = items.get(wo.item_id) if wo else None
        levels = [pdm_health.get(eq_code(r, no), {}).get("level", "NORMAL")
                  for r in ("CONV", "DELTA")]
        if snap:
            shipped += snap.line.counters.crates_shipped
        cells.append({
            "cell_no": no, "active": no in active,
            "state": snap.line.state if snap else "OFF",
            "error_text": snap.line.error_text if snap else "",
            "product": snap.product.model_dump() if snap and snap.product else None,
            "counters": snap.line.counters.model_dump() if snap else None,
            "work_order": {
                "wo_no": wo.wo_no, "item_code": item.code if item else None,
                "target_qty": wo.target_qty, "good_qty": wo.good_qty,
                "progress": round(wo.good_qty / wo.target_qty, 3) if wo.target_qty else 0,
            } if wo else None,
            "queue": int(waiting.get(no, 0)),
            "pdm_level": "CRITICAL" if "CRITICAL" in levels else
                         "WARNING" if "WARNING" in levels else "NORMAL",
            "oee": oee(db, now, hours, cycle, line_id=cell_line_id(no)) if no in active else None,
        })

    # 설비 건강도(역할 × 사용 중 설비)
    equipment = []
    for eq in db.scalars(select(Equipment).order_by(Equipment.id)):
        cell = cell_of(eq.code)
        if cell is None or cell not in active or not any(
                eq.code == eq_code(r, cell) for r in HEALTH_ROLES):
            continue
        h = pdm_health.get(eq.code)
        equipment.append({"code": eq.code, "name": equipment_name(eq.code), "cell_no": cell,
                          "state": eq.state, "health": h["health"] if h else None,
                          "pdm_level": h["level"] if h else "NORMAL"})

    # 오늘 계획서 진행률(ERP 요구) · 품질 파레토 · 정비
    today = date.today()
    schedules = []
    for sc in db.scalars(select(ProductionSchedule).where(
            ProductionSchedule.plan_date >= today - timedelta(days=1))
            .order_by(ProductionSchedule.id.desc()).limit(6)):
        total = sum(p.planned_qty for p in sc.plans)
        done = sum(min(p.produced_qty, p.planned_qty) for p in sc.plans)
        colors = sorted({c for p in sc.plans if (c := color_of_item(items[p.item_id].code))})
        schedules.append({"id": sc.id, "schedule_no": sc.schedule_no, "name": sc.name,
                          "status": sc.status, "plan_date": sc.plan_date.isoformat(),
                          "total": total, "produced": done,
                          "progress": round(done / total, 3) if total else 0,
                          "colors": [COLORS[c].hex for c in colors],
                          "cells_used": (sc.allocation or {}).get("cells_used")})
    pareto = [{"code": c, "qty": int(q)} for c, q in db.execute(
        select(QualityRecord.defect_code, func.sum(QualityRecord.qty))
        .group_by(QualityRecord.defect_code).order_by(func.sum(QualityRecord.qty).desc())
        .limit(6)).all()]
    mo_open = int(db.scalar(select(func.count()).select_from(MaintenanceOrder).where(
        MaintenanceOrder.status != "CLOSED")) or 0)
    erp = erp_summary(db)

    good, defect = k["good_pieces"], k["defect_pieces"]
    states = [str(c["state"]) for c in cells if c["active"]]
    return {
        "ts": now.isoformat(),
        "cell_count": len(active), "max_cells": MAX_CELLS,
        "line": {"state": "RUNNING" if "RUNNING" in states else states[0] if states else "IDLE",
                 "running_cells": states.count("RUNNING"),
                 "hw_mode": rt.settings.hw_mode if rt is not None else "sim",
                 "error_text": next((c["error_text"] for c in cells if c["error_text"]), "")},
        "kpi": {"oee": k["oee"], "availability": k["availability"],
                "performance": k["performance"], "quality": k["quality"],
                "produced_boxes": int(wo_sum[1] or 0), "planned_boxes": int(wo_sum[0] or 0),
                "defect_rate": round(defect / (good + defect), 4) if good + defect else 0.0,
                "window_hours": hours},
        "cells": cells,
        "hourly": hourly(db, now, min(max(bucket_min, 1), 24 * 60)),
        "work_orders": {"waiting": wo_counts.get("WAITING", 0),
                        "running": wo_counts.get("RUNNING", 0),
                        "completed": wo_counts.get("COMPLETED", 0),
                        "aborted": wo_counts.get("ABORTED", 0)},
        "logistics": {
            "box_capacity": cfg.box_capacity, "crate_capacity": cfg.crate_capacity,
            "crates_shipped": shipped,
            "shipments_pending": ship_counts.get("PENDING", 0),
            "shipments_confirmed": ship_counts.get("CONFIRMED", 0),
        },
        "requirements": {
            "open_orders": erp["open_orders"], "backlog_boxes": erp["backlog_boxes"],
            "due_soon": erp["due_soon"], "late": erp["late"],
            "shortage_items": erp["shortage_items"], "backlog_by_color": erp["backlog_by_color"],
            "maintenance_open": mo_open, "waiting_work_orders": wo_counts.get("WAITING", 0),
            "unassigned_work_orders": int(waiting.get(None, 0)),
        },
        "schedules": schedules,
        "quality_pareto": pareto,
        "equipment": equipment,
        "alerts": [a for a in list_alert_rows(db, None, 20) if a["status"] != "CLOSED"],
    }
