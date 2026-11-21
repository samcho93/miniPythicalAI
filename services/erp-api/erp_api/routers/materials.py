"""자재 소요(MRP) · 구매 발주 · 입고, 공급처, ERP 요약 지표."""

import math
from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from erp_api.service import SERVICE, get_item_by_code, post_txn
from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.enums import (
    OrderStatus,
    PlanStatus,
    PurchaseStatus,
    ScheduleStatus,
    ShipmentStatus,
    TxnType,
)
from factory_common.models import (
    Bom,
    Inventory,
    Item,
    ProductionPlan,
    ProductionSchedule,
    PurchaseOrder,
    SalesOrder,
    Shipment,
    Supplier,
)

router = APIRouter(tags=["materials"])
LOT_SIZE = 100  # 구매 발주 단위(올림)
SUPPLIER_FOR = {"RAW": "S-001", "PACKAGING": "S-002"}


class SupplierIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)


class PurchaseIn(BaseModel):
    item_code: str
    qty: int = Field(gt=0, le=1_000_000)
    supplier_code: str | None = None
    due_date: date | None = None


class ReceiveIn(BaseModel):
    qty: int | None = Field(default=None, gt=0, description="없으면 남은 수량 전부")


class MrpIn(BaseModel):
    schedule_id: int | None = None


# --- 공급처 -------------------------------------------------------------------
@router.get("/suppliers")
def suppliers(db: DbDep) -> list[dict[str, Any]]:
    return [{"id": s.id, "code": s.code, "name": s.name}
            for s in db.scalars(select(Supplier).order_by(Supplier.code))]


@router.post("/suppliers", status_code=201)
def create_supplier(body: SupplierIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    if db.scalar(select(Supplier).where(Supplier.code == body.code)):
        raise HTTPException(409, f"이미 있는 공급처 코드입니다: {body.code}")
    s = Supplier(code=body.code, name=body.name)
    db.add(s)
    write_audit(db, SERVICE, actor, "supplier.create", body.code, body.model_dump())
    db.commit()
    return {"id": s.id, "code": s.code, "name": s.name}


# --- MRP ---------------------------------------------------------------------
def _open_demand(db: Session, schedule_id: int | None) -> dict[int, int]:
    """완제품 품목 → 앞으로 생산할 수량(계획 − 실적). schedule_id 가 있으면 그 계획서만."""
    stmt = select(ProductionPlan).where(ProductionPlan.status != PlanStatus.COMPLETED)
    if schedule_id is not None:
        stmt = stmt.where(ProductionPlan.schedule_id == schedule_id)
    else:  # 취소 · 완료된 계획서는 제외
        closed = select(ProductionSchedule.id).where(ProductionSchedule.status.in_(
            [ScheduleStatus.CANCELLED, ScheduleStatus.COMPLETED]))
        stmt = stmt.where((ProductionPlan.schedule_id.is_(None)) |
                          (ProductionPlan.schedule_id.not_in(closed)))
    out: dict[int, int] = {}
    for p in db.scalars(stmt):
        out[p.item_id] = out.get(p.item_id, 0) + max(0, p.planned_qty - p.produced_qty)
    return out


def mrp_rows(db: Session, schedule_id: int | None = None) -> list[dict[str, Any]]:
    items = {i.id: i for i in db.scalars(select(Item))}
    stock = {inv.item_id: inv.qty_on_hand for inv in db.scalars(select(Inventory))}
    on_order: dict[int, int] = {}
    for po in db.scalars(select(PurchaseOrder).where(
            PurchaseOrder.status.in_([PurchaseStatus.OPEN, PurchaseStatus.PARTIAL]))):
        on_order[po.item_id] = on_order.get(po.item_id, 0) + po.qty - po.received_qty
    gross: dict[int, int] = {}
    for parent, qty in _open_demand(db, schedule_id).items():
        for b in db.scalars(select(Bom).where(Bom.parent_item_id == parent)):
            gross[b.component_item_id] = gross.get(b.component_item_id, 0) + qty * b.qty_per
    rows = []
    for item_id, item in sorted(items.items(), key=lambda kv: kv[1].code):
        if item.item_type == "FINISHED":
            continue
        need = gross.get(item_id, 0)
        have, coming = stock.get(item_id, 0), on_order.get(item_id, 0)
        shortage = max(0, need + item.safety_stock - have - coming)
        rows.append({
            "item_code": item.code, "item_name": item.name, "item_type": item.item_type,
            "color": item.color, "required": need, "on_hand": have, "on_order": coming,
            "safety_stock": item.safety_stock, "projected": have + coming - need,
            "shortage": shortage,
            "suggested_qty": math.ceil(shortage / LOT_SIZE) * LOT_SIZE if shortage else 0,
            "lead_time_days": item.lead_time_days, "unit_cost": item.unit_cost,
        })
    return rows


@router.get("/mrp")
def mrp(db: DbDep, schedule_id: int | None = None) -> dict[str, Any]:
    """자재 소요 계획: BOM 전개 → 총소요 − 가용재고(현재고 + 발주잔) + 안전재고 = 부족분."""
    rows = mrp_rows(db, schedule_id)
    return {"schedule_id": schedule_id, "lot_size": LOT_SIZE, "rows": rows,
            "shortage_items": sum(1 for r in rows if r["shortage"] > 0)}


# --- 구매 발주 ------------------------------------------------------------------
def _po_out(db: Session, po: PurchaseOrder) -> dict[str, Any]:
    item = db.get(Item, po.item_id)
    sup = db.get(Supplier, po.supplier_id)
    return {"id": po.id, "po_no": po.po_no, "item_code": item.code if item else None,
            "item_name": item.name if item else None,
            "supplier_code": sup.code if sup else None, "supplier_name": sup.name if sup else None,
            "qty": po.qty, "received_qty": po.received_qty, "status": po.status,
            "due_date": po.due_date.isoformat() if po.due_date else None, "source": po.source,
            "amount": po.qty * (item.unit_cost if item else 0),
            "created_at": po.created_at.isoformat(),
            "received_at": po.received_at.isoformat() if po.received_at else None}


def _create_po(db: Session, actor: str, item: Item, qty: int, supplier_code: str | None,
               due: date | None, source: str) -> PurchaseOrder:
    code = supplier_code or SUPPLIER_FOR.get(item.item_type, "S-001")
    sup = db.scalar(select(Supplier).where(Supplier.code == code))
    if sup is None:
        raise HTTPException(404, f"공급처를 찾을 수 없습니다: {code}")
    po = PurchaseOrder(po_no=tmp_no(), supplier_id=sup.id, item_id=item.id, qty=qty,
                       status=PurchaseStatus.OPEN, source=source,
                       due_date=due or date.today() + timedelta(days=item.lead_time_days))
    db.add(po)
    db.flush()
    po.po_no = final_no("PO", po.id)
    write_audit(db, SERVICE, actor, "purchase.create", po.po_no,
                {"item_code": item.code, "qty": qty, "supplier": code, "source": source})
    return po


@router.get("/purchase-orders")
def purchase_orders(db: DbDep, status: PurchaseStatus | None = None) -> list[dict[str, Any]]:
    stmt = select(PurchaseOrder).order_by(PurchaseOrder.id.desc()).limit(200)
    if status:
        stmt = stmt.where(PurchaseOrder.status == status)
    return [_po_out(db, po) for po in db.scalars(stmt)]


@router.post("/purchase-orders", status_code=201)
def create_po(body: PurchaseIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    item = get_item_by_code(db, body.item_code)
    if item.item_type == "FINISHED":
        raise HTTPException(422, "완제품은 구매하지 않고 생산합니다.")
    po = _create_po(db, actor, item, body.qty, body.supplier_code, body.due_date, "MANUAL")
    db.commit()
    return _po_out(db, po)


@router.post("/purchase-orders/from-mrp", status_code=201)
def po_from_mrp(body: MrpIn, db: DbDep, actor: ActorDep) -> list[dict[str, Any]]:
    """MRP 부족분만큼 구매 발주를 한 번에 만듭니다(발주 단위로 올림)."""
    out = []
    for row in mrp_rows(db, body.schedule_id):
        if row["suggested_qty"] > 0:
            item = get_item_by_code(db, row["item_code"])
            out.append(_create_po(db, actor, item, row["suggested_qty"], None, None, "MRP"))
    db.commit()
    return [_po_out(db, po) for po in out]


@router.post("/purchase-orders/{po_id}/receive")
def receive_po(po_id: int, body: ReceiveIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """입고: 재고 증가(RECEIPT, ref=PO). 다 받으면 RECEIVED."""
    po = db.get(PurchaseOrder, po_id)
    if po is None:
        raise HTTPException(404, "구매 발주를 찾을 수 없습니다.")
    if po.status not in (PurchaseStatus.OPEN, PurchaseStatus.PARTIAL):
        raise HTTPException(409, f"입고할 수 없는 상태입니다: {po.status}")
    remain = po.qty - po.received_qty
    qty = min(body.qty or remain, remain)
    post_txn(db, po.item_id, qty, TxnType.RECEIPT, ref_type="purchase_order", ref_no=po.po_no,
             note="구매 입고")
    po.received_qty += qty
    po.status = PurchaseStatus.RECEIVED if po.received_qty >= po.qty else PurchaseStatus.PARTIAL
    if po.status == PurchaseStatus.RECEIVED:
        po.received_at = datetime.now(UTC)
    write_audit(db, SERVICE, actor, "purchase.receive", po.po_no, {"qty": qty})
    db.commit()
    return _po_out(db, po)


@router.post("/purchase-orders/{po_id}/cancel")
def cancel_po(po_id: int, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    po = db.get(PurchaseOrder, po_id)
    if po is None:
        raise HTTPException(404, "구매 발주를 찾을 수 없습니다.")
    if po.status != PurchaseStatus.OPEN:
        raise HTTPException(409, "입고 전(OPEN) 발주만 취소할 수 있습니다.")
    po.status = PurchaseStatus.CANCELLED
    write_audit(db, SERVICE, actor, "purchase.cancel", po.po_no, {})
    db.commit()
    return _po_out(db, po)


# --- 요약 ---------------------------------------------------------------------
@router.get("/summary")
def summary(db: DbDep) -> dict[str, Any]:
    """ERP 요약: 수주 잔량 · 납기 임박 · 재고 금액 · 자재 부족 · 오늘 계획 · 출고."""
    today = date.today()
    items = {i.id: i for i in db.scalars(select(Item))}
    open_orders = db.scalars(select(SalesOrder).where(
        SalesOrder.status != OrderStatus.SHIPPED)).all()
    backlog = sum(ln.qty - ln.shipped_qty for o in open_orders for ln in o.lines)
    due_soon = [o for o in open_orders if o.due_date and o.due_date <= today + timedelta(days=2)]
    late = [o for o in open_orders if o.due_date and o.due_date < today]
    stock_value = sum(inv.qty_on_hand * items[inv.item_id].unit_cost
                      for inv in db.scalars(select(Inventory)) if inv.item_id in items)
    shortage = [r for r in mrp_rows(db) if r["shortage"] > 0]
    schedules = db.scalars(select(ProductionSchedule).where(
        ProductionSchedule.plan_date == today)).all()
    shipped_today = db.scalars(select(Shipment).where(
        Shipment.status == ShipmentStatus.CONFIRMED,
        Shipment.shipped_at >= datetime.combine(today, datetime.min.time(), tzinfo=UTC))).all()
    backlog_by_color: dict[str, int] = {}
    for o in open_orders:
        for ln in o.lines:
            color = items[ln.item_id].color or "WHT"
            backlog_by_color[color] = backlog_by_color.get(color, 0) + ln.qty - ln.shipped_qty
    return {
        "open_orders": len(open_orders), "backlog_boxes": backlog,
        "due_soon": len(due_soon), "late": len(late),
        "stock_value": stock_value, "shortage_items": len(shortage),
        "shortages": shortage[:8],
        "schedules_today": [{"id": s.id, "schedule_no": s.schedule_no, "name": s.name,
                             "status": s.status} for s in schedules],
        "shipped_today_boxes": sum(ln.qty for s in shipped_today for ln in s.lines),
        "backlog_by_color": backlog_by_color,
        "open_purchase_orders": db.scalar(select(func.count()).select_from(PurchaseOrder).where(
            PurchaseOrder.status.in_([PurchaseStatus.OPEN, PurchaseStatus.PARTIAL]))) or 0,
    }
