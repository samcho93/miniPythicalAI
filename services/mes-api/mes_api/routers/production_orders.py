"""MES 생산오더 수신 · 공정 · 검사 (ISA-95 L3).

- ERP 가 릴리스한 생산오더를 받아(다운로드) 배정안(split)마다 작업지시를 만들고, 라우팅 공정을 전개합니다.
- 작업지시 상태에 따라 공정이 진행되고(대기 → 진행 → 완료), 실적(적재함 LOT)마다 공정 수량이 늘어납니다.
- 실적마다 검사 계획에 따라 검사 LOT 을 만들고(합격/불합격),
  ERP 로 실적 확인(자재 출고 · 완제품 입고)을 보냅니다.
"""

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.contracts import OrderSplit, ProductionOrderDownload
from factory_common.enums import (
    InspectionDecision,
    ItemType,
    OperationStatus,
    WorkOrderStatus,
)
from factory_common.models import (
    InspectionLot,
    Item,
    ProductionResult,
    WoOperation,
    WorkOrder,
)
from mes_api.routers.master_data import inspection_plan_for, routing_for, work_center_code
from mes_api.service import SERVICE, get_item_by_code

router = APIRouter(prefix="/production-orders", tags=["mes-production-orders"])


# --- 공정 -------------------------------------------------------------------------
def explode_operations(db: Session, wo: WorkOrder, item_code: str) -> None:
    """라우팅 공정 → 작업지시 공정(작업장 = 역할 × 배정 설비)."""
    routing = routing_for(db, item_code)
    if routing is None:
        return
    wo.routing_code = routing.code
    for op in routing.operations:
        db.add(WoOperation(work_order_id=wo.id, op_no=int(op["op_no"]), name=op["name"],
                           work_center=work_center_code(db, op["role"], wo.cell_no) or op["role"],
                           std_time_s=float(op.get("std_time_s", 0)),
                           status=OperationStatus.WAITING))


def operations_on_status(db: Session, wo: WorkOrder) -> None:
    """작업지시 시작 · 완료 · 설비 변경에 맞춰 공정 상태 · 작업장을 맞춥니다.

    연속 흐름 라인이라 공정이 동시에 진행됩니다(시작 때 모두 진행, 완료 때 모두 완료)."""
    now = datetime.now(UTC)
    for op in db.scalars(select(WoOperation).where(WoOperation.work_order_id == wo.id)):
        if wo.status == WorkOrderStatus.RUNNING and op.status == OperationStatus.WAITING:
            op.status = OperationStatus.RUNNING
            op.started_at = now
        elif wo.status in (WorkOrderStatus.COMPLETED, WorkOrderStatus.ABORTED) and \
                op.status != OperationStatus.DONE:
            op.status = OperationStatus.DONE
            op.finished_at = now
        if wo.cell_no is not None and op.work_center and not op.work_center.startswith("WC-"):
            op.work_center = work_center_code(db, op.work_center, wo.cell_no) or op.work_center


def add_operation_qty(db: Session, wo: WorkOrder, qty: int) -> None:
    for op in db.scalars(select(WoOperation).where(WoOperation.work_order_id == wo.id)):
        op.qty_done += qty


# --- 검사 -------------------------------------------------------------------------
def inspect_crate(db: Session, wo: WorkOrder, item_code: str, lot_no: str, boxes: int,
                  pieces_per_box: list[int], scrap_pieces: int) -> InspectionLot:
    plan = inspection_plan_for(db, item_code)
    pieces = sum(pieces_per_box) if pieces_per_box else boxes * 4
    measured = {
        "BOXES_PER_CRATE": float(boxes),
        "PIECES_PER_BOX": float(min(pieces_per_box)) if pieces_per_box else 4.0,
        "DEFECT_RATE": round(scrap_pieces / (pieces + scrap_pieces), 4)
        if pieces + scrap_pieces else 0.0,
    }
    results = []
    ok = True
    for ch in (plan.characteristics if plan else []):
        v = measured.get(ch["kind"])
        lo, hi = ch.get("lower"), ch.get("upper")
        passed = v is not None and (lo is None or v >= lo) and (hi is None or v <= hi)
        ok = ok and passed
        results.append({"code": ch["code"], "name": ch["name"], "kind": ch["kind"], "value": v,
                        "lower": lo, "upper": hi, "unit": ch.get("unit"), "ok": passed})
    lot = InspectionLot(insp_no=tmp_no(), work_order_id=wo.id, lot_no=lot_no,
                        plan_code=plan.code if plan else None, results=results,
                        decision=InspectionDecision.ACCEPT if ok else InspectionDecision.REJECT)
    db.add(lot)
    db.flush()
    lot.insp_no = final_no("QI", lot.id)
    return lot


def goods_movements(db: Session, wo: WorkOrder, item_code: str, boxes: int, accept: bool,
                    scrap_pieces: int) -> list[dict[str, Any]]:
    """실적 → ERP 자재 이동: 자재 출고(BOM × 박스, 원자재는 픽 실패 폐기분 포함) + 완제품 입고(합격분)."""
    out: list[dict[str, Any]] = []
    for c in wo.components or []:
        qty = float(c["qty_per"]) * boxes
        comp = db.scalar(select(Item).where(Item.code == c["item_code"]))
        if comp is not None and comp.item_type == ItemType.RAW:
            qty += scrap_pieces
        if qty > 0:
            out.append({"item_code": c["item_code"], "movement": "GI", "qty": qty})
    if accept and boxes > 0:
        out.append({"item_code": item_code, "movement": "GR", "qty": boxes})
    return out


# --- API ---------------------------------------------------------------------------
@router.post("", status_code=201)
def receive(body: ProductionOrderDownload, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """ERP 생산오더 수신 → 배정안마다 작업지시(멱등: split.key) + 공정 전개."""
    item = get_item_by_code(db, body.item_code)
    splits = body.splits or []
    if not splits:
        splits = [OrderSplit(key=body.pro_no, qty=body.qty)]
    wos: list[str] = []
    components = [c.model_dump() for c in body.components]
    for sp in splits:
        wo = db.scalar(select(WorkOrder).where(WorkOrder.plan_no == sp.key))
        if wo is None:
            wo = WorkOrder(
                wo_no=tmp_no(), plan_no=sp.key, item_id=item.id, target_qty=sp.qty,
                status=WorkOrderStatus.WAITING, cell_no=sp.cell_no, seq=sp.seq,
                priority=body.priority, planned_start=sp.planned_start,
                planned_end=sp.planned_end, pro_no=body.pro_no, components=components)
            db.add(wo)
            db.flush()
            wo.wo_no = final_no("WO", wo.id)
            explode_operations(db, wo, item.code)
        wos.append(wo.wo_no)
    write_audit(db, SERVICE, actor, "production_order.receive", body.pro_no,
                {"work_orders": wos, "qty": body.qty, "item_code": body.item_code})
    db.commit()
    return {"pro_no": body.pro_no, "work_orders": wos}


def _wo_detail(db: Session, wo: WorkOrder) -> dict[str, Any]:
    ops = db.scalars(select(WoOperation).where(WoOperation.work_order_id == wo.id)
                     .order_by(WoOperation.op_no)).all()
    insp = db.scalars(select(InspectionLot).where(InspectionLot.work_order_id == wo.id)
                      .order_by(InspectionLot.id.desc())).all()
    return {
        "wo_no": wo.wo_no, "status": wo.status, "cell_no": wo.cell_no, "seq": wo.seq,
        "target_qty": wo.target_qty, "good_qty": wo.good_qty, "defect_qty": wo.defect_qty,
        "routing_code": wo.routing_code, "components": wo.components or [],
        "planned_start": wo.planned_start.isoformat() if wo.planned_start else None,
        "planned_end": wo.planned_end.isoformat() if wo.planned_end else None,
        "started_at": wo.started_at.isoformat() if wo.started_at else None,
        "completed_at": wo.completed_at.isoformat() if wo.completed_at else None,
        "operations": [{"op_no": o.op_no, "name": o.name, "work_center": o.work_center,
                        "std_time_s": o.std_time_s, "status": o.status, "qty_done": o.qty_done,
                        "planned_s": round(o.std_time_s * wo.target_qty, 1)} for o in ops],
        "inspections": [_insp_out(i) for i in insp],
    }


def _insp_out(i: InspectionLot) -> dict[str, Any]:
    return {"insp_no": i.insp_no, "lot_no": i.lot_no, "plan_code": i.plan_code,
            "decision": i.decision, "results": i.results, "created_at": i.created_at.isoformat()}


@router.get("")
def list_orders(db: DbDep, limit: int = 50) -> list[dict[str, Any]]:
    """MES 가 받은 생산오더(작업지시 묶음)."""
    rows = db.scalars(select(WorkOrder).where(WorkOrder.pro_no.is_not(None))
                      .order_by(WorkOrder.id.desc())).all()
    items = {i.id: i for i in db.scalars(select(Item))}
    groups: dict[str, list[WorkOrder]] = {}
    for w in rows:
        groups.setdefault(str(w.pro_no), []).append(w)
    out = []
    for pro_no, wos in list(groups.items())[:limit]:
        it = items.get(wos[0].item_id)
        statuses = {w.status for w in wos}
        status = ("COMPLETED" if statuses <= {WorkOrderStatus.COMPLETED} else
                  "RUNNING" if WorkOrderStatus.RUNNING in statuses or
                  WorkOrderStatus.COMPLETED in statuses else "WAITING")
        out.append({
            "pro_no": pro_no, "item_code": it.code if it else None,
            "color": it.color if it else None, "status": status,
            "qty": sum(w.target_qty for w in wos), "good_qty": sum(w.good_qty for w in wos),
            "work_orders": [_wo_detail(db, w) for w in sorted(wos, key=lambda w: w.id)],
        })
    return out


@router.get("/inspection-lots")
def inspection_lots(db: DbDep, limit: int = 100) -> list[dict[str, Any]]:
    rows = db.scalars(select(InspectionLot).order_by(InspectionLot.id.desc())
                      .limit(min(max(limit, 1), 500)))
    wos = {w.id: w.wo_no for w in db.scalars(select(WorkOrder))}
    return [{**_insp_out(i), "wo_no": wos.get(i.work_order_id)} for i in rows]


@router.get("/work-orders/{wo_no}")
def work_order_detail(wo_no: str, db: DbDep) -> dict[str, Any]:
    wo = db.scalar(select(WorkOrder).where(WorkOrder.wo_no == wo_no))
    if wo is None:
        raise HTTPException(404, "작업지시를 찾을 수 없습니다.")
    detail = _wo_detail(db, wo)
    detail["results"] = [{"lot_no": r.lot.lot_no, "good_qty": r.good_qty,
                          "erp_synced": r.erp_synced, "created_at": r.created_at.isoformat()}
                         for r in db.scalars(select(ProductionResult).where(
                             ProductionResult.work_order_id == wo.id)
                             .order_by(ProductionResult.id))]
    return detail
