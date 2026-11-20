"""출고 등록·확정. 확정 시 완제품 재고 차감 + 수주 출고 수량·상태 반영."""

from collections.abc import Sequence
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from erp_api.schemas import ShipmentIn, ShipmentOut
from erp_api.service import SERVICE, post_txn
from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.enums import OrderStatus, ShipmentStatus, TxnType
from factory_common.models import SalesOrder, SalesOrderLine, Shipment, ShipmentLine

router = APIRouter(prefix="/shipments", tags=["shipments"])


@router.get("", response_model=list[ShipmentOut])
def list_shipments(db: DbDep, status: ShipmentStatus | None = None) -> Sequence[Shipment]:
    stmt = select(Shipment).options(selectinload(Shipment.lines)).order_by(Shipment.id.desc())
    if status:
        stmt = stmt.where(Shipment.status == status)
    return db.scalars(stmt).all()


@router.post("", response_model=ShipmentOut, status_code=201)
def create_shipment(body: ShipmentIn, db: DbDep, actor: ActorDep) -> Shipment:
    order = db.get(SalesOrder, body.sales_order_id)
    if order is None:
        raise HTTPException(404, "수주를 찾을 수 없습니다.")
    order_lines = {ln.id: ln for ln in order.lines}
    shipment = Shipment(
        shipment_no=tmp_no(), sales_order_id=order.id, status=ShipmentStatus.PENDING
    )
    for ln in body.lines:
        sol = order_lines.get(ln.sales_order_line_id)
        if sol is None:
            raise HTTPException(422, f"해당 수주의 라인이 아닙니다: {ln.sales_order_line_id}")
        if sol.shipped_qty + ln.qty > sol.qty:
            left = sol.qty - sol.shipped_qty
            raise HTTPException(409, f"수주 잔량 초과: 잔량 {left}, 요청 {ln.qty}")
        shipment.lines.append(
            ShipmentLine(
                sales_order_line_id=sol.id, item_id=sol.item_id, qty=ln.qty, lot_no=ln.lot_no
            )
        )
    db.add(shipment)
    db.flush()
    shipment.shipment_no = final_no("SH", shipment.id)
    write_audit(db, SERVICE, actor, "shipment.create", shipment.shipment_no, body.model_dump())
    db.commit()
    return shipment


@router.post("/{shipment_id}/confirm", response_model=ShipmentOut)
def confirm_shipment(shipment_id: int, db: DbDep, actor: ActorDep) -> Shipment:
    shipment = db.get(Shipment, shipment_id)
    if shipment is None:
        raise HTTPException(404, "출고를 찾을 수 없습니다.")
    if shipment.status != ShipmentStatus.PENDING:
        raise HTTPException(409, "이미 확정된 출고입니다.")

    for line in shipment.lines:
        sol = db.get(SalesOrderLine, line.sales_order_line_id)
        assert sol is not None
        if sol.shipped_qty + line.qty > sol.qty:
            raise HTTPException(409, f"수주 잔량 초과: 라인 {sol.id}")
        # 재고 부족이면 409 로 중단되고, 커밋 전이므로 전체가 롤백됩니다.
        post_txn(db, line.item_id, -line.qty, TxnType.SHIPMENT, "shipment", shipment.shipment_no)
        sol.shipped_qty += line.qty

    shipment.status = ShipmentStatus.CONFIRMED
    shipment.shipped_at = datetime.now(UTC)
    db.flush()
    order = db.get(SalesOrder, shipment.sales_order_id)
    assert order is not None
    remaining = db.scalars(
        select(SalesOrderLine).where(
            SalesOrderLine.sales_order_id == order.id,
            SalesOrderLine.shipped_qty < SalesOrderLine.qty,
        )
    ).first()
    order.status = OrderStatus.SHIPPED if remaining is None else OrderStatus.PARTIALLY_SHIPPED
    write_audit(db, SERVICE, actor, "shipment.confirm", shipment.shipment_no, {})
    db.commit()
    return shipment
