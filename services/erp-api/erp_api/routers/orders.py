"""수주 입력·조회."""

from collections.abc import Sequence

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from erp_api.schemas import OrderIn, OrderOut
from erp_api.service import SERVICE, get_item_by_code
from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.enums import OrderStatus
from factory_common.models import Customer, SalesOrder, SalesOrderLine

router = APIRouter(prefix="/orders", tags=["orders"])


@router.get("", response_model=list[OrderOut])
def list_orders(db: DbDep, status: OrderStatus | None = None) -> Sequence[SalesOrder]:
    stmt = select(SalesOrder).options(selectinload(SalesOrder.lines)).order_by(SalesOrder.id.desc())
    if status:
        stmt = stmt.where(SalesOrder.status == status)
    return db.scalars(stmt).all()


@router.get("/{order_id}", response_model=OrderOut)
def get_order(order_id: int, db: DbDep) -> SalesOrder:
    order = db.get(SalesOrder, order_id)
    if order is None:
        raise HTTPException(404, "수주를 찾을 수 없습니다.")
    return order


@router.post("", response_model=OrderOut, status_code=201)
def create_order(body: OrderIn, db: DbDep, actor: ActorDep) -> SalesOrder:
    customer = db.scalar(select(Customer).where(Customer.code == body.customer_code))
    if customer is None:
        raise HTTPException(404, f"고객을 찾을 수 없습니다: {body.customer_code}")
    order = SalesOrder(
        order_no=tmp_no(),
        customer_id=customer.id,
        status=OrderStatus.OPEN,
        due_date=body.due_date,
        priority=body.priority,
        lines=[],
    )
    for ln in body.lines:
        item = get_item_by_code(db, ln.item_code)
        price = ln.unit_price if ln.unit_price is not None else item.unit_cost
        order.lines.append(SalesOrderLine(item_id=item.id, qty=ln.qty, unit_price=price))
    db.add(order)
    db.flush()
    order.order_no = final_no("SO", order.id)
    write_audit(db, SERVICE, actor, "order.create", order.order_no, body.model_dump(mode="json"))
    db.commit()
    return order
