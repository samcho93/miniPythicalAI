"""디스패치 보드: 설비(셀)별 작업지시 대기열 · 순서 바꾸기 · 배정 저장/불러오기 · 설비별 실적 · 상태 이력.

설비 대기열의 순서(seq)대로 라인 런타임(MES 연동)이 작업지시를 시작합니다.
진행 중(RUNNING)인 작업지시는 옮길 수 없고, 대기(WAITING)만 설비 · 순서를 바꿉니다.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.api import ActorDep, DbDep, write_audit
from factory_common.cells import COLORS, MAX_CELLS, color_of_item, eq_code
from factory_common.enums import WorkOrderStatus
from factory_common.lineconfig import load_line_config
from factory_common.models import Equipment, EquipmentStateLog, Item, ProductionResult, WorkOrder
from factory_common.planning import box_cycle_s
from mes_api.service import SERVICE

router = APIRouter(prefix="/dispatch", tags=["dispatch"])
FORMAT = "minifactory.dispatch.v1"
ACTIVE = (WorkOrderStatus.WAITING, WorkOrderStatus.RUNNING)


class ReorderIn(BaseModel):
    """설비 cell_no 의 대기열 순서(작업지시 id). 다른 설비에서 끌어온 대기 작업지시도 포함 가능."""

    cell_no: int | None = Field(default=None, ge=1, le=MAX_CELLS, description="None = 미배정")
    work_order_ids: list[int]


class DispatchFile(BaseModel):
    format: str = FORMAT
    assignments: list[dict[str, Any]]  # [{wo_no, cell_no, seq}]


def _wo_dict(w: WorkOrder, items: dict[int, Item], cycle: float) -> dict[str, Any]:
    it = items.get(w.item_id)
    color = color_of_item(it.code) if it else None
    remain = max(0, w.target_qty - w.good_qty)
    return {
        "id": w.id, "wo_no": w.wo_no, "plan_no": w.plan_no,
        "item_code": it.code if it else None, "item_name": it.name if it else None,
        "color": color, "hex": COLORS[color].hex if color else None,
        "target_qty": w.target_qty, "good_qty": w.good_qty, "defect_qty": w.defect_qty,
        "progress": round(w.good_qty / w.target_qty, 3) if w.target_qty else 0,
        "remaining_min": round(remain * cycle / 60, 1), "status": w.status,
        "cell_no": w.cell_no, "seq": w.seq, "priority": w.priority,
        "planned_start": w.planned_start.isoformat() if w.planned_start else None,
        "planned_end": w.planned_end.isoformat() if w.planned_end else None,
        "started_at": w.started_at.isoformat() if w.started_at else None,
        "completed_at": w.completed_at.isoformat() if w.completed_at else None,
    }


def _order_key(w: WorkOrder) -> tuple[int, int, int, int]:
    return (0 if w.status == WorkOrderStatus.RUNNING else 1, w.seq, w.priority, w.id)


@router.get("")
def board(db: DbDep, include_done: int = 0) -> dict[str, Any]:
    """설비별 대기열(진행 중 → 순서) + 미배정. include_done=n 이면 설비마다 최근 완료 n건도."""
    items = {i.id: i for i in db.scalars(select(Item))}
    cycle = box_cycle_s(load_line_config())
    active = db.scalars(select(WorkOrder).where(WorkOrder.status.in_(ACTIVE))).all()
    cells = []
    for no in range(1, MAX_CELLS + 1):
        mine = sorted((w for w in active if w.cell_no == no), key=_order_key)
        done = db.scalars(select(WorkOrder).where(
            WorkOrder.cell_no == no, WorkOrder.status == WorkOrderStatus.COMPLETED)
            .order_by(WorkOrder.completed_at.desc()).limit(include_done)).all() \
            if include_done else []
        cells.append({
            "cell_no": no, "equipment_code": eq_code("LINE", no),
            "queue": [_wo_dict(w, items, cycle) for w in mine],
            "done": [_wo_dict(w, items, cycle) for w in done],
            "load_min": round(sum(max(0, w.target_qty - w.good_qty) for w in mine)
                              * cycle / 60, 1),
        })
    unassigned = sorted((w for w in active if w.cell_no is None), key=_order_key)
    return {"cells": cells, "unassigned": [_wo_dict(w, items, cycle) for w in unassigned],
            "box_cycle_s": round(cycle, 2)}


@router.post("/reorder")
def reorder(body: ReorderIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """설비 대기열을 주어진 순서로 저장합니다(대기 작업지시만 옮김, 진행 중은 순서만 유지)."""
    seq = 1
    for wid in body.work_order_ids:
        w = db.get(WorkOrder, wid)
        if w is None:
            raise HTTPException(404, f"작업지시를 찾을 수 없습니다: {wid}")
        if w.status == WorkOrderStatus.RUNNING:
            if w.cell_no != body.cell_no:
                raise HTTPException(409, f"진행 중인 {w.wo_no} 는 다른 설비로 옮길 수 없습니다.")
            continue
        if w.status != WorkOrderStatus.WAITING:
            raise HTTPException(409, f"{w.wo_no} 는 대기 상태가 아닙니다: {w.status}")
        w.cell_no, w.seq = body.cell_no, seq
        seq += 1
    write_audit(db, SERVICE, actor, "dispatch.reorder", f"cell {body.cell_no}",
                body.model_dump())
    db.commit()
    return board(db)


@router.get("/export", response_model=DispatchFile)
def export(db: DbDep) -> DispatchFile:
    rows = db.scalars(select(WorkOrder).where(WorkOrder.status.in_(ACTIVE))).all()
    return DispatchFile(assignments=[{"wo_no": w.wo_no, "cell_no": w.cell_no, "seq": w.seq}
                                     for w in sorted(rows, key=_order_key)])


@router.post("/import")
def import_(body: DispatchFile, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """저장해 둔 배정(작업지시 번호 → 설비 · 순서)을 대기 작업지시에 다시 적용합니다."""
    if body.format != FORMAT:
        raise HTTPException(422, f"지원하지 않는 형식입니다: {body.format}")
    applied, skipped = 0, []
    for a in body.assignments:
        w = db.scalar(select(WorkOrder).where(WorkOrder.wo_no == a.get("wo_no")))
        cell = a.get("cell_no")
        if w is None or w.status != WorkOrderStatus.WAITING or (
                cell is not None and not 1 <= int(cell) <= MAX_CELLS):
            skipped.append(a.get("wo_no"))
            continue
        w.cell_no, w.seq = cell, int(a.get("seq", 0))
        applied += 1
    write_audit(db, SERVICE, actor, "dispatch.import", "dispatch",
                {"applied": applied, "skipped": skipped})
    db.commit()
    return {"applied": applied, "skipped": skipped, **board(db)}


# --- 설비별 실적 · 상태 이력(간트) ----------------------------------------------------
@router.get("/timeline")
def timeline(db: DbDep, hours: float = 8.0) -> dict[str, Any]:
    """설비(LINE-0n)별 상태 구간 + 작업지시 구간(계획 · 실제) — 대시보드 간트 차트용."""
    now = datetime.now(UTC)
    since = now - timedelta(hours=min(max(hours, 0.25), 72))
    items = {i.id: i for i in db.scalars(select(Item))}
    out = []
    for no in range(1, MAX_CELLS + 1):
        eq = db.scalar(select(Equipment).where(Equipment.code == eq_code("LINE", no)))
        logs = [] if eq is None else db.scalars(select(EquipmentStateLog).where(
            EquipmentStateLog.equipment_id == eq.id, EquipmentStateLog.ts >= since)
            .order_by(EquipmentStateLog.ts)).all()
        prev = None if eq is None else db.scalar(select(EquipmentStateLog).where(
            EquipmentStateLog.equipment_id == eq.id, EquipmentStateLog.ts < since)
            .order_by(EquipmentStateLog.ts.desc()).limit(1))
        segs: list[dict[str, Any]] = []
        cur_state = prev.state if prev else None
        cur_start = since
        for lg in logs:
            ts = _utc(lg.ts)
            if cur_state is not None and ts > cur_start:
                segs.append({"state": cur_state, "start": cur_start.isoformat(),
                             "end": ts.isoformat()})
            cur_state, cur_start = lg.state, ts
        if cur_state is not None:
            segs.append({"state": cur_state, "start": cur_start.isoformat(),
                         "end": now.isoformat()})
        wos = db.scalars(select(WorkOrder).where(
            WorkOrder.cell_no == no,
            (WorkOrder.completed_at.is_(None)) | (WorkOrder.completed_at >= since))
            .order_by(WorkOrder.id)).all()
        jobs = []
        for w in wos:
            it = items.get(w.item_id)
            color = color_of_item(it.code) if it else None
            jobs.append({
                "wo_no": w.wo_no, "item_code": it.code if it else None, "color": color,
                "hex": COLORS[color].hex if color else None, "status": w.status,
                "target_qty": w.target_qty, "good_qty": w.good_qty,
                "planned_start": w.planned_start.isoformat() if w.planned_start else None,
                "planned_end": w.planned_end.isoformat() if w.planned_end else None,
                "started_at": w.started_at.isoformat() if w.started_at else None,
                "completed_at": w.completed_at.isoformat() if w.completed_at else None,
            })
        out.append({"cell_no": no, "states": segs, "jobs": jobs,
                    "results": _results(db, no, since)})
    return {"since": since.isoformat(), "now": now.isoformat(), "cells": out}


def _results(db: Session, cell: int, since: datetime) -> list[dict[str, Any]]:
    rows = db.execute(select(ProductionResult.created_at, ProductionResult.good_qty)
                      .join(WorkOrder, WorkOrder.id == ProductionResult.work_order_id)
                      .where(WorkOrder.cell_no == cell, ProductionResult.created_at >= since)
                      .order_by(ProductionResult.created_at)).all()
    return [{"ts": _utc(ts).isoformat(), "qty": q} for ts, q in rows]


def _utc(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)
