"""작업오더: 생성(ERP 전송 수신), 시작·완료·중단."""

from collections.abc import Sequence
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import select

from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.contracts import WorkOrderCreate
from factory_common.enums import WorkOrderStatus
from factory_common.models import WorkOrder
from mes_api.schemas import WorkOrderOut
from mes_api.service import SERVICE, get_item_by_code

router = APIRouter(prefix="/work-orders", tags=["work-orders"])


def _get(db: DbDep, wo_id: int) -> WorkOrder:
    wo = db.get(WorkOrder, wo_id)
    if wo is None:
        raise HTTPException(404, "작업오더를 찾을 수 없습니다.")
    return wo


@router.get("", response_model=list[WorkOrderOut])
def list_work_orders(db: DbDep, status: WorkOrderStatus | None = None) -> Sequence[WorkOrder]:
    stmt = select(WorkOrder).order_by(WorkOrder.id.desc())
    if status:
        stmt = stmt.where(WorkOrder.status == status)
    return db.scalars(stmt).all()


@router.get("/{wo_id}", response_model=WorkOrderOut)
def get_work_order(wo_id: int, db: DbDep) -> WorkOrder:
    return _get(db, wo_id)


@router.post("", response_model=WorkOrderOut, status_code=201)
def create_work_order(
    body: WorkOrderCreate, db: DbDep, actor: ActorDep, response: Response
) -> WorkOrder:
    """plan_no 가 같은 작업오더가 이미 있으면 새로 만들지 않고 그대로 반환합니다(200)."""
    if body.plan_no:
        existing = db.scalar(select(WorkOrder).where(WorkOrder.plan_no == body.plan_no))
        if existing is not None:
            response.status_code = 200
            return existing
    item = get_item_by_code(db, body.item_code)
    wo = WorkOrder(
        wo_no=tmp_no(),
        plan_no=body.plan_no,
        item_id=item.id,
        target_qty=body.target_qty,
        status=WorkOrderStatus.WAITING,
    )
    db.add(wo)
    db.flush()
    wo.wo_no = final_no("WO", wo.id)
    write_audit(db, SERVICE, actor, "work_order.create", wo.wo_no, body.model_dump())
    db.commit()
    return wo


def _transition(
    db: DbDep, actor: str, wo_id: int, allowed: set[WorkOrderStatus], to: WorkOrderStatus
) -> WorkOrder:
    wo = _get(db, wo_id)
    if wo.status not in allowed:
        raise HTTPException(409, f"현재 상태({wo.status})에서는 {to} 로 바꿀 수 없습니다.")
    now = datetime.now(UTC)
    if to == WorkOrderStatus.RUNNING:
        wo.started_at = now
    else:
        wo.completed_at = now
    wo.status = to
    write_audit(db, SERVICE, actor, f"work_order.{to.lower()}", wo.wo_no, {})
    db.commit()
    return wo


@router.post("/{wo_id}/start", response_model=WorkOrderOut)
def start(wo_id: int, db: DbDep, actor: ActorDep) -> WorkOrder:
    return _transition(db, actor, wo_id, {WorkOrderStatus.WAITING}, WorkOrderStatus.RUNNING)


@router.post("/{wo_id}/complete", response_model=WorkOrderOut)
def complete(wo_id: int, db: DbDep, actor: ActorDep) -> WorkOrder:
    return _transition(db, actor, wo_id, {WorkOrderStatus.RUNNING}, WorkOrderStatus.COMPLETED)


@router.post("/{wo_id}/abort", response_model=WorkOrderOut)
def abort(wo_id: int, db: DbDep, actor: ActorDep) -> WorkOrder:
    allowed = {WorkOrderStatus.WAITING, WorkOrderStatus.RUNNING}
    return _transition(db, actor, wo_id, allowed, WorkOrderStatus.ABORTED)
