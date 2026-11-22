"""생산계획 수립 → MES 작업오더 전송."""

from collections.abc import Sequence

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from erp_api.routers.production_orders import (
    ReleaseIn,
    availability,
    create_for_plan,
    download_to_mes,
    mark_released,
    shortage_error,
)
from erp_api.schemas import PlanIn, PlanOut
from erp_api.service import SERVICE, get_item_by_code
from factory_common.api import ActorDep, DbDep, PeerDep, final_no, tmp_no, write_audit
from factory_common.contracts import OrderSplit
from factory_common.enums import PlanStatus
from factory_common.models import ProductionPlan, SalesOrderLine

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
def release_plan(plan_id: int, db: DbDep, actor: ActorDep, mes: PeerDep,
                 body: ReleaseIn | None = None) -> ProductionPlan:
    """생산계획 한 줄을 생산오더로 만들어 릴리스합니다(자재 가용성 확인 → MES 다운로드, 미배정).

    MES 쪽은 생산오더 · 작업 키 기준 멱등이라 재시도해도 안전합니다.
    """
    plan = db.get(ProductionPlan, plan_id)
    if plan is None:
        raise HTTPException(404, "생산계획을 찾을 수 없습니다.")
    if plan.status != PlanStatus.DRAFT:
        raise HTTPException(409, f"이미 전송되었거나 완료된 계획입니다: {plan.status}")
    pro = create_for_plan(db, plan, actor)
    atp = availability(db, [pro])
    if not atp["ok"] and not (body and body.allow_shortage):
        db.commit()
        raise shortage_error(atp)
    split = OrderSplit(key=plan.plan_no, qty=plan.planned_qty)
    db.commit()  # 서비스 간 호출 동안 DB 트랜잭션을 열어 두지 않습니다.
    wos = download_to_mes(mes, db, pro, [split], actor)
    mark_released(db, pro, wos, atp, actor, forced=not atp["ok"])
    write_audit(db, SERVICE, actor, "plan.release", plan.plan_no,
                {"production_order": pro.pro_no, "work_orders": wos})
    db.commit()
    db.refresh(plan)
    return plan
