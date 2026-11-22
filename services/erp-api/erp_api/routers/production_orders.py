"""ERP 생산오더(PP).

계획 → 생산오더 → 자재 가용성(ATP) · 예약 → 릴리스(MES 다운로드) → 실적 확인(GI · GR) → TECO.

실제 기업의 ERP(L4) · MES(L3) 분담을 따릅니다.
- ERP 는 무엇을 · 얼마나 · 언제까지(생산오더)와 자재(BOM 소요 · 예약 · 출고)를 관리합니다.
- MES 는 생산오더를 받아 작업지시 · 공정 · 설비 배정 · 검사로 실행하고,
  적재함 LOT 마다 실적을 확인해 돌려보냅니다.
- 실적 확인(confirmation)은 lot_no 기준 멱등이며 자재 출고(GI) · 완제품 입고(GR) · 폐기(SCRAP)를
  함께 기록합니다.
- 예약 = 릴리스된 오더의 (소요 − 출고). 가용 = 현재고 − 다른 오더 예약.
  부족하면 릴리스를 막고 구매를 제안합니다.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from erp_api.service import SERVICE, get_item_by_code, post_txn
from factory_common.api import ActorDep, DbDep, PeerDep, final_no, tmp_no, write_audit
from factory_common.contracts import (
    ComponentReq,
    OrderSplit,
    ProductionConfirmationIn,
    ProductionOrderDownload,
)
from factory_common.enums import (
    OrderStatus,
    PlanStatus,
    ProductionOrderStatus,
    PurchaseStatus,
    ScheduleStatus,
    TxnType,
)
from factory_common.models import (
    Bom,
    Inventory,
    Item,
    ProductionConfirmation,
    ProductionOrder,
    ProductionPlan,
    ProductionSchedule,
    PurchaseOrder,
    SalesOrder,
    SalesOrderLine,
)

router = APIRouter(prefix="/production-orders", tags=["production-orders"])
REF_PRO = "production_order"
OPEN_STATUSES = (ProductionOrderStatus.RELEASED, ProductionOrderStatus.IN_PROCESS)


class ReleaseIn(BaseModel):
    allow_shortage: bool = False  # 부족해도 릴리스(감사 기록) — 실습용 예외 처리


# --- 조회 · 계산 -------------------------------------------------------------------
def bom_snapshot(db: Session, item: Item, qty: int) -> list[dict[str, Any]]:
    out = []
    for b in db.scalars(select(Bom).where(Bom.parent_item_id == item.id)):
        comp = db.get(Item, b.component_item_id)
        if comp is not None:
            out.append({"item_code": comp.code, "qty_per": b.qty_per,
                        "required": round(b.qty_per * qty, 3), "issued": 0.0})
    return out


def reservations(db: Session, exclude: Iterable[int] = ()) -> dict[str, float]:
    """릴리스된 생산오더의 남은 자재 소요(= 소요 − 출고) 합계."""
    skip = set(exclude)
    out: dict[str, float] = {}
    for pro in db.scalars(select(ProductionOrder).where(
            ProductionOrder.status.in_(list(OPEN_STATUSES)))):
        if pro.id in skip:
            continue
        for c in pro.components or []:
            left = max(0.0, float(c["required"]) - float(c.get("issued", 0)))
            out[c["item_code"]] = out.get(c["item_code"], 0.0) + left
    return out


def availability(db: Session, pros: list[ProductionOrder]) -> dict[str, Any]:
    """여러 생산오더를 함께 릴리스할 때의 자재 가용성(ATP)."""
    reserved = reservations(db, exclude=[p.id for p in pros])
    need: dict[str, float] = {}
    for p in pros:
        for c in p.components or []:
            left = max(0.0, float(c["required"]) - float(c.get("issued", 0)))
            need[c["item_code"]] = need.get(c["item_code"], 0.0) + left
    rows: list[dict[str, Any]] = []
    for code, req in sorted(need.items()):
        item = get_item_by_code(db, code)
        on_hand = db.scalar(select(Inventory.qty_on_hand).where(
            Inventory.item_id == item.id)) or 0
        on_order = sum(po.qty - po.received_qty for po in db.scalars(select(PurchaseOrder).where(
            PurchaseOrder.item_id == item.id,
            PurchaseOrder.status.in_([PurchaseStatus.OPEN, PurchaseStatus.PARTIAL]))))
        avail = on_hand - reserved.get(code, 0.0)
        rows.append({"item_code": code, "item_name": item.name, "required": round(req, 3),
                     "on_hand": on_hand, "reserved_other": round(reserved.get(code, 0.0), 3),
                     "available": round(avail, 3), "on_order": on_order,
                     "shortage": round(max(0.0, req - avail), 3)})
    return {"ok": all(float(r["shortage"]) <= 0 for r in rows), "rows": rows,
            "checked_at": datetime.now(UTC).isoformat()}


def _out(db: Session, pro: ProductionOrder, full: bool = False) -> dict[str, Any]:
    item = db.get(Item, pro.item_id)
    plan = db.get(ProductionPlan, pro.plan_id) if pro.plan_id else None
    so_no = None
    if pro.sales_order_line_id:
        line = db.get(SalesOrderLine, pro.sales_order_line_id)
        order = db.get(SalesOrder, line.sales_order_id) if line else None
        so_no = order.order_no if order else None
    out: dict[str, Any] = {
        "id": pro.id, "pro_no": pro.pro_no, "status": pro.status,
        "item_code": item.code if item else None, "item_name": item.name if item else None,
        "color": item.color if item else None,
        "qty": pro.qty, "confirmed_qty": pro.confirmed_qty, "scrap_qty": pro.scrap_qty,
        "progress": round(pro.confirmed_qty / pro.qty, 3) if pro.qty else 0,
        "due_date": pro.due_date.isoformat() if pro.due_date else None,
        "priority": pro.priority, "plan_no": plan.plan_no if plan else None,
        "schedule_id": pro.schedule_id, "order_no": so_no,
        "components": pro.components, "atp": pro.atp,
        "work_order_nos": pro.work_order_nos or [],
        "created_by": pro.created_by, "created_at": pro.created_at.isoformat(),
        "released_at": pro.released_at.isoformat() if pro.released_at else None,
        "teco_at": pro.teco_at.isoformat() if pro.teco_at else None,
    }
    if full:
        out["confirmations"] = [{
            "conf_no": c.conf_no, "wo_no": c.wo_no, "lot_no": c.lot_no,
            "yield_qty": c.yield_qty, "scrap_qty": c.scrap_qty, "movements": c.movements,
            "inspection": c.inspection, "final": c.final, "created_at": c.created_at.isoformat(),
        } for c in db.scalars(select(ProductionConfirmation).where(
            ProductionConfirmation.pro_id == pro.id).order_by(ProductionConfirmation.id))]
    return out


def _get(db: Session, pro_no: str) -> ProductionOrder:
    pro = db.scalar(select(ProductionOrder).where(ProductionOrder.pro_no == pro_no))
    if pro is None:
        raise HTTPException(404, f"생산오더를 찾을 수 없습니다: {pro_no}")
    return pro


# --- 생성 · 릴리스 -------------------------------------------------------------------
def create_for_plan(db: Session, plan: ProductionPlan, actor: str) -> ProductionOrder:
    """생산계획 한 줄 → 생산오더(CREATED). 계획당 하나(이미 있으면 그대로)."""
    pro = db.scalar(select(ProductionOrder).where(ProductionOrder.plan_id == plan.id))
    if pro is not None:
        return pro
    item = db.get(Item, plan.item_id)
    assert item is not None
    pro = ProductionOrder(
        pro_no=tmp_no(), plan_id=plan.id, schedule_id=plan.schedule_id,
        sales_order_line_id=plan.sales_order_line_id, item_id=item.id, qty=plan.planned_qty,
        status=ProductionOrderStatus.CREATED, due_date=plan.due_date, priority=plan.priority,
        components=bom_snapshot(db, item, plan.planned_qty), created_by=actor)
    db.add(pro)
    db.flush()
    pro.pro_no = final_no("PRO", pro.id)
    write_audit(db, SERVICE, actor, "production_order.create", pro.pro_no,
                {"plan_no": plan.plan_no, "item_code": item.code, "qty": plan.planned_qty})
    return pro


def download_to_mes(mes: httpx.Client, db: Session, pro: ProductionOrder,
                    splits: list[OrderSplit], actor: str) -> list[str]:
    """MES 로 생산오더를 내려보내고 생성된 작업지시 번호를 돌려줍니다(MES 는 멱등)."""
    item = db.get(Item, pro.item_id)
    assert item is not None
    body = ProductionOrderDownload(
        pro_no=pro.pro_no, item_code=item.code, qty=pro.qty, priority=pro.priority,
        due_date=pro.due_date.isoformat() if pro.due_date else None,
        components=[ComponentReq(item_code=c["item_code"], qty_per=c["qty_per"])
                    for c in pro.components or []],
        splits=splits)
    try:
        r = mes.post("/api/mes/production-orders", json=body.model_dump(mode="json"),
                     headers={"X-Actor": actor})
    except httpx.HTTPError as exc:
        raise HTTPException(502, "MES 에 연결할 수 없습니다. 잠시 후 다시 릴리스하세요.") from exc
    if r.status_code >= 300:
        raise HTTPException(502, f"MES 생산오더 수신 실패 ({r.status_code}): {r.text}")
    return [str(w) for w in r.json()["work_orders"]]


def mark_released(db: Session, pro: ProductionOrder, wos: list[str], atp: dict[str, Any],
                  actor: str, forced: bool) -> None:
    pro.work_order_nos = wos
    pro.status = ProductionOrderStatus.RELEASED
    pro.released_at = datetime.now(UTC)
    pro.atp = atp
    plan = db.get(ProductionPlan, pro.plan_id) if pro.plan_id else None
    if plan is not None:
        plan.work_order_nos = wos
        plan.work_order_no = wos[0] if wos else None
        plan.status = PlanStatus.RELEASED
    if pro.sales_order_line_id is not None:
        line = db.get(SalesOrderLine, pro.sales_order_line_id)
        order = db.get(SalesOrder, line.sales_order_id) if line else None
        if order is not None and order.status == OrderStatus.OPEN:
            order.status = OrderStatus.IN_PRODUCTION
    write_audit(db, SERVICE, actor, "production_order.release", pro.pro_no,
                {"work_orders": wos, "atp_ok": atp.get("ok"), "forced": forced})


def shortage_error(atp: dict[str, Any]) -> HTTPException:
    short = [r for r in atp["rows"] if r["shortage"] > 0]
    text = ", ".join(f"{r['item_code']} {r['shortage']:g} 부족" for r in short)
    return HTTPException(409, {"code": "MATERIAL_SHORTAGE", "atp": atp,
                               "message": f"자재 가용성 부족으로 릴리스할 수 없습니다: {text}. "
                                          "자재 · 구매에서 발주 · 입고하거나 "
                                          "'부족해도 릴리스'를 선택하세요."})


@router.get("")
def list_orders(db: DbDep, status: ProductionOrderStatus | None = None,
                limit: int = 100) -> list[dict[str, Any]]:
    stmt = select(ProductionOrder).order_by(ProductionOrder.id.desc()).limit(
        min(max(limit, 1), 500))
    if status:
        stmt = stmt.where(ProductionOrder.status == status)
    return [_out(db, p) for p in db.scalars(stmt)]


@router.get("/reservations")
def list_reservations(db: DbDep) -> list[dict[str, Any]]:
    """자재별 예약(릴리스된 오더의 남은 소요)과 가용 재고."""
    res = reservations(db)
    out = []
    for code, qty in sorted(res.items()):
        item = get_item_by_code(db, code)
        on_hand = db.scalar(select(Inventory.qty_on_hand).where(
            Inventory.item_id == item.id)) or 0
        out.append({"item_code": code, "item_name": item.name, "on_hand": on_hand,
                    "reserved": round(qty, 3), "available": round(on_hand - qty, 3)})
    return out


@router.get("/{pro_no}")
def get_order(pro_no: str, db: DbDep) -> dict[str, Any]:
    return _out(db, _get(db, pro_no), full=True)


@router.get("/{pro_no}/atp")
def check_atp(pro_no: str, db: DbDep) -> dict[str, Any]:
    pro = _get(db, pro_no)
    return availability(db, [pro])


@router.post("/{pro_no}/release")
def release_order(pro_no: str, body: ReleaseIn, db: DbDep, actor: ActorDep,
                  mes: PeerDep) -> dict[str, Any]:
    """단독 릴리스(계획서를 거치지 않은 오더): 가용성 확인 → MES 다운로드(미배정, MES 가 설비 배정)."""
    pro = _get(db, pro_no)
    if pro.status != ProductionOrderStatus.CREATED:
        raise HTTPException(409, f"생성 상태의 오더만 릴리스할 수 있습니다: {pro.status}")
    atp = availability(db, [pro])
    if not atp["ok"] and not body.allow_shortage:
        raise shortage_error(atp)
    plan = db.get(ProductionPlan, pro.plan_id) if pro.plan_id else None
    key = plan.plan_no if plan is not None else pro.pro_no
    db.commit()
    wos = download_to_mes(mes, db, pro, [OrderSplit(key=key, qty=pro.qty)], actor)
    pro = _get(db, pro_no)
    mark_released(db, pro, wos, atp, actor, forced=not atp["ok"])
    db.commit()
    return _out(db, pro, full=True)


@router.post("/{pro_no}/teco")
def teco(pro_no: str, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """기술적 완료: 남은 예약을 풀고 더 이상 실적을 받지 않습니다(부분 완료 포함)."""
    pro = _get(db, pro_no)
    if pro.status not in OPEN_STATUSES:
        raise HTTPException(409, f"진행 중인 오더만 TECO 할 수 있습니다: {pro.status}")
    _set_teco(db, pro)
    write_audit(db, SERVICE, actor, "production_order.teco", pro.pro_no,
                {"confirmed_qty": pro.confirmed_qty})
    db.commit()
    return _out(db, pro, full=True)


@router.post("/{pro_no}/close")
def close(pro_no: str, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    pro = _get(db, pro_no)
    if pro.status != ProductionOrderStatus.TECO:
        raise HTTPException(409, "TECO 된 오더만 마감할 수 있습니다.")
    pro.status = ProductionOrderStatus.CLOSED
    write_audit(db, SERVICE, actor, "production_order.close", pro.pro_no, {})
    db.commit()
    return _out(db, pro, full=True)


def _set_teco(db: Session, pro: ProductionOrder) -> None:
    pro.status = ProductionOrderStatus.TECO
    pro.teco_at = datetime.now(UTC)
    plan = db.get(ProductionPlan, pro.plan_id) if pro.plan_id else None
    if plan is not None:
        plan.status = PlanStatus.COMPLETED
        if plan.schedule_id is not None:
            sc = db.get(ProductionSchedule, plan.schedule_id)
            if sc is not None and sc.status == ScheduleStatus.RELEASED and all(
                    p.status == PlanStatus.COMPLETED for p in sc.plans):
                sc.status = ScheduleStatus.COMPLETED


# --- MES → ERP 실적 확인 ---------------------------------------------------------------
@router.post("/confirmations", status_code=201)
def confirm(body: ProductionConfirmationIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """적재함 LOT 실적: 자재 출고(GI) · 완제품 입고(GR) · 폐기 기록, 오더 · 계획 진척, 다 되면 TECO."""
    dup = db.scalar(select(ProductionConfirmation).where(
        ProductionConfirmation.lot_no == body.lot_no))
    pro = _get(db, body.pro_no)
    if dup is not None:
        return {"duplicate": True, "conf_no": dup.conf_no, "order": _out(db, pro)}
    if pro.status not in (*OPEN_STATUSES, ProductionOrderStatus.TECO):
        raise HTTPException(409, f"실적을 받을 수 없는 오더 상태입니다: {pro.status}")
    comps = {c["item_code"]: dict(c) for c in pro.components or []}
    for m in body.movements:
        item = get_item_by_code(db, m.item_code)
        qty = int(round(m.qty))
        if m.movement == "GR":
            post_txn(db, item.id, qty, TxnType.RECEIPT, REF_PRO, body.lot_no,
                     note=f"{pro.pro_no} 생산 입고")
        else:
            # 생산은 이미 물리적으로 끝났으므로 출고는 막지 않습니다(음수면 재고 차이로 드러남).
            post_txn(db, item.id, -qty, TxnType.ISSUE, REF_PRO, body.lot_no,
                     note=f"{pro.pro_no} {'폐기' if m.movement == 'SCRAP' else '자재 출고'}",
                     allow_negative=True)
            if m.item_code in comps:
                comps[m.item_code]["issued"] = round(
                    float(comps[m.item_code].get("issued", 0)) + m.qty, 3)
    pro.components = list(comps.values())
    pro.confirmed_qty += body.yield_qty
    pro.scrap_qty += body.scrap_qty
    if pro.status == ProductionOrderStatus.RELEASED:
        pro.status = ProductionOrderStatus.IN_PROCESS
    plan = db.get(ProductionPlan, pro.plan_id) if pro.plan_id else None
    if plan is not None:
        plan.produced_qty += body.yield_qty
    conf = ProductionConfirmation(
        conf_no=tmp_no(), pro_id=pro.id, wo_no=body.wo_no, lot_no=body.lot_no,
        yield_qty=body.yield_qty, scrap_qty=body.scrap_qty,
        movements=[m.model_dump() for m in body.movements], inspection=body.inspection,
        final=body.final)
    db.add(conf)
    db.flush()
    conf.conf_no = final_no("CF", conf.id)
    if pro.status != ProductionOrderStatus.TECO and pro.confirmed_qty >= pro.qty:
        _set_teco(db, pro)
    write_audit(db, SERVICE, actor, "production_order.confirm", pro.pro_no,
                body.model_dump(mode="json"))
    db.commit()
    return {"duplicate": False, "conf_no": conf.conf_no, "order": _out(db, pro)}


def find_order_for_work_order(db: Session, wo_no: str) -> ProductionOrder | None:
    for pro in db.scalars(select(ProductionOrder).where(
            ProductionOrder.work_order_nos.is_not(None))):
        if wo_no in (pro.work_order_nos or []):
            return pro
    return None

