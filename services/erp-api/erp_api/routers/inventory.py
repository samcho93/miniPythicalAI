"""재고 조회·조정, MES 실적에 따른 생산 입고."""

from collections.abc import Sequence

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from erp_api.schemas import AdjustIn, InventoryOut, ReceiptOut, TxnOut
from erp_api.service import SERVICE, get_item_by_code, post_txn
from factory_common.api import ActorDep, DbDep, write_audit
from factory_common.contracts import ProductionReceipt
from factory_common.enums import PlanStatus, ScheduleStatus, TxnType
from factory_common.models import (
    Bom,
    Inventory,
    InventoryTxn,
    Item,
    ProductionConfirmation,
    ProductionPlan,
    ProductionSchedule,
)


def find_plan_for_work_order(db: Session, wo_no: str) -> ProductionPlan | None:
    """작업지시 번호 → 생산계획(단일 work_order_no 또는 분할된 work_order_nos 에 포함)."""
    plan = db.scalar(select(ProductionPlan).where(ProductionPlan.work_order_no == wo_no))
    if plan is not None:
        return plan
    for p in db.scalars(select(ProductionPlan).where(ProductionPlan.work_order_nos.is_not(None),
                                                    ProductionPlan.status != PlanStatus.COMPLETED)):
        if wo_no in (p.work_order_nos or []):
            return p
    return None


def complete_schedule_if_done(db: Session, schedule_id: int | None) -> None:
    if schedule_id is None:
        return
    sc = db.get(ProductionSchedule, schedule_id)
    if sc is not None and sc.status == ScheduleStatus.RELEASED and all(
            p.status == PlanStatus.COMPLETED for p in sc.plans):
        sc.status = ScheduleStatus.COMPLETED


router = APIRouter(prefix="/inventory", tags=["inventory"])

REF_PRODUCTION = "production_result"


@router.get("", response_model=list[InventoryOut])
def list_inventory(db: DbDep) -> list[InventoryOut]:
    stmt = (
        select(Item.code, Item.name, Item.item_type, Inventory.qty_on_hand)
        .join(Inventory, Inventory.item_id == Item.id, isouter=True)
        .order_by(Item.code)
    )
    return [
        InventoryOut(item_code=c, item_name=n, item_type=t, qty_on_hand=q or 0)
        for c, n, t, q in db.execute(stmt)
    ]


@router.get("/txns", response_model=list[TxnOut])
def list_txns(db: DbDep, item_code: str | None = None, limit: int = 100) -> Sequence[InventoryTxn]:
    stmt = select(InventoryTxn).order_by(InventoryTxn.id.desc()).limit(min(max(limit, 1), 1000))
    if item_code:
        stmt = stmt.where(InventoryTxn.item_id == get_item_by_code(db, item_code).id)
    return db.scalars(stmt).all()


@router.post("/adjustments", response_model=InventoryOut, status_code=201)
def adjust(body: AdjustIn, db: DbDep, actor: ActorDep) -> InventoryOut:
    if body.qty == 0:
        raise HTTPException(422, "조정 수량은 0 이 될 수 없습니다.")
    item = get_item_by_code(db, body.item_code)
    inv = post_txn(db, item.id, body.qty, TxnType.ADJUST, "adjustment", None, body.note)
    write_audit(db, SERVICE, actor, "inventory.adjust", item.code, body.model_dump())
    db.commit()
    return InventoryOut(
        item_code=item.code,
        item_name=item.name,
        item_type=item.item_type,
        qty_on_hand=inv.qty_on_hand,
    )


@router.post("/production-receipts", response_model=ReceiptOut)
def production_receipt(body: ProductionReceipt, db: DbDep, actor: ActorDep) -> ReceiptOut:
    """MES 실적 확정 → 완제품 입고 + BOM 자재 백플러시 + 생산계획 진척. lot_no 기준 멱등."""
    item = get_item_by_code(db, body.item_code)
    already = db.scalar(
        select(InventoryTxn).where(
            InventoryTxn.txn_type == TxnType.RECEIPT,
            InventoryTxn.ref_type == REF_PRODUCTION,
            InventoryTxn.ref_no == body.lot_no,
        )
    )
    if already is None:  # 생산오더 실적 확인으로 이미 입고된 LOT 도 중복으로 봅니다
        conf = db.scalar(select(ProductionConfirmation).where(
            ProductionConfirmation.lot_no == body.lot_no))
        if conf is not None:
            current = db.scalar(select(Inventory.qty_on_hand).where(
                Inventory.item_id == item.id)) or 0
            return ReceiptOut(lot_no=body.lot_no, item_code=item.code, qty=conf.yield_qty,
                              qty_on_hand=current, duplicate=True)
    if already is not None:
        current = db.scalar(select(Inventory.qty_on_hand).where(Inventory.item_id == item.id)) or 0
        return ReceiptOut(
            lot_no=body.lot_no, item_code=item.code, qty=already.qty,
            qty_on_hand=current, duplicate=True,
        )

    inv = post_txn(db, item.id, body.qty, TxnType.RECEIPT, REF_PRODUCTION, body.lot_no)
    # 백플러시: 생산은 이미 물리적으로 끝났으므로 자재 재고가 음수가 되어도 입고를 막지 않습니다.
    for bom in db.scalars(select(Bom).where(Bom.parent_item_id == item.id)):
        post_txn(
            db, bom.component_item_id, -bom.qty_per * body.qty, TxnType.ISSUE,
            REF_PRODUCTION, body.lot_no, allow_negative=True,
        )

    plan = find_plan_for_work_order(db, body.work_order_no)
    if plan is not None:
        plan.produced_qty += body.qty
        wos = plan.work_order_nos or ([plan.work_order_no] if plan.work_order_no else [])
        # 작업지시가 하나면 그 완료로, 여러 건(설비 분할)이면 계획 수량 달성으로 완료
        if (len(wos) <= 1 and body.work_order_completed) or plan.produced_qty >= plan.planned_qty:
            plan.status = PlanStatus.COMPLETED
        complete_schedule_if_done(db, plan.schedule_id)

    write_audit(db, SERVICE, actor, "inventory.production_receipt", body.lot_no, body.model_dump())
    db.commit()
    return ReceiptOut(
        lot_no=body.lot_no, item_code=item.code, qty=body.qty,
        qty_on_hand=inv.qty_on_hand, duplicate=False,
    )
