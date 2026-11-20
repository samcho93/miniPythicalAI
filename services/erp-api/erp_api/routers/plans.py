"""생산계획 수립 → MES 작업오더 전송."""

from collections.abc import Sequence

import httpx
from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from erp_api.schemas import PlanIn, PlanOut
from erp_api.service import SERVICE, get_item_by_code
from factory_common.api import ActorDep, DbDep, PeerDep, final_no, tmp_no, write_audit
from factory_common.contracts import WorkOrderCreate
from factory_common.enums import OrderStatus, PlanStatus
from factory_common.models import Item, ProductionPlan, SalesOrder, SalesOrderLine

router = APIRouter(prefix="/plans", tags=["plans"])


@router.get("", response_model=list[PlanOut])
def list_plans(db: DbDep, status: PlanStatus | None = None) -> Sequence[ProductionPlan]:
    stmt = select(ProductionPlan).order_by(ProductionPlan.id.desc())
    if status:
        stmt = stmt.where(ProductionPlan.status == status)
    return db.scalars(stmt).all()


@router.post("", response_model=PlanOut, status_code=201)
def create_plan(body: PlanIn, db: DbDep, actor: ActorDep) -> ProductionPlan:
    if body.sales_order_line_id is not None:
        line = db.get(SalesOrderLine, body.sales_order_line_id)
        if line is None:
            raise HTTPException(404, "수주 라인을 찾을 수 없습니다.")
        item_id = line.item_id
        qty = body.planned_qty or (line.qty - line.shipped_qty)
        if qty <= 0:
            raise HTTPException(409, "이미 전량 출고된 수주 라인입니다.")
    elif body.item_code and body.planned_qty:
        item_id, qty = get_item_by_code(db, body.item_code).id, body.planned_qty
    else:
        raise HTTPException(422, "sales_order_line_id 또는 item_code + planned_qty 가 필요합니다.")

    plan = ProductionPlan(
        plan_no=tmp_no(),
        sales_order_line_id=body.sales_order_line_id,
        item_id=item_id,
        planned_qty=qty,
        status=PlanStatus.DRAFT,
    )
    db.add(plan)
    db.flush()
    plan.plan_no = final_no("PP", plan.id)
    write_audit(db, SERVICE, actor, "plan.create", plan.plan_no, body.model_dump())
    db.commit()
    return plan


@router.post("/{plan_id}/release", response_model=PlanOut)
def release_plan(plan_id: int, db: DbDep, actor: ActorDep, mes: PeerDep) -> ProductionPlan:
    """생산계획을 MES 작업오더로 전송합니다.

    MES 쪽은 plan_no 기준 멱등이라 재시도해도 안전합니다.
    """
    plan = db.get(ProductionPlan, plan_id)
    if plan is None:
        raise HTTPException(404, "생산계획을 찾을 수 없습니다.")
    if plan.status != PlanStatus.DRAFT:
        raise HTTPException(409, f"이미 전송되었거나 완료된 계획입니다: {plan.status}")
    item = db.get(Item, plan.item_id)
    assert item is not None
    payload = WorkOrderCreate(
        plan_no=plan.plan_no, item_code=item.code, target_qty=plan.planned_qty
    )
    db.commit()  # 서비스 간 호출 동안 DB 트랜잭션을 열어 두지 않습니다.

    try:
        resp = mes.post(
            "/api/mes/work-orders", json=payload.model_dump(), headers={"X-Actor": actor}
        )
    except httpx.HTTPError as exc:
        raise HTTPException(502, "MES 에 연결할 수 없습니다. 잠시 후 다시 전송하세요.") from exc
    if resp.status_code >= 300:
        raise HTTPException(502, f"MES 작업오더 생성 실패 ({resp.status_code}): {resp.text}")

    plan.work_order_no = resp.json()["wo_no"]
    plan.status = PlanStatus.RELEASED
    if plan.sales_order_line_id is not None:
        line = db.get(SalesOrderLine, plan.sales_order_line_id)
        order = db.get(SalesOrder, line.sales_order_id) if line else None
        if order is not None and order.status == OrderStatus.OPEN:
            order.status = OrderStatus.IN_PRODUCTION
    write_audit(
        db, SERVICE, actor, "plan.release", plan.plan_no, {"work_order_no": plan.work_order_no}
    )
    db.commit()
    return plan
