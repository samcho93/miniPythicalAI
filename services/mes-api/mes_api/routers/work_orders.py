"""작업오더: 생성(ERP 전송 수신), 시작·완료·중단."""

from collections.abc import Sequence
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import select

from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.contracts import WorkOrderCreate
from factory_common.enums import WorkOrderStatus
from factory_common.models import Item, WorkOrder
from mes_api.routers.production_orders import operations_on_status
from mes_api.schemas import AssignIn, WorkOrderOut
from mes_api.service import SERVICE, get_item_by_code

router = APIRouter(prefix="/work-orders", tags=["work-orders"])


def _get(db: DbDep, wo_id: int) -> WorkOrder:
    wo = db.get(WorkOrder, wo_id)
    if wo is None:
        raise HTTPException(404, "작업오더를 찾을 수 없습니다.")
    return wo


def _out(db: DbDep, rows: Sequence[WorkOrder]) -> list[WorkOrderOut]:
    codes = {i.id: i.code for i in db.scalars(select(Item).where(
        Item.id.in_({w.item_id for w in rows})))}
    return [WorkOrderOut.model_validate(w).model_copy(update={"item_code": codes.get(w.item_id)})
            for w in rows]


@router.get("", response_model=list[WorkOrderOut])
def list_work_orders(
    db: DbDep, status: WorkOrderStatus | None = None, cell_no: int | None = None,
    unassigned: bool = False,
) -> list[WorkOrderOut]:
    stmt = select(WorkOrder).order_by(WorkOrder.id.desc())
    if status:
        stmt = stmt.where(WorkOrder.status == status)
    if cell_no is not None:
        stmt = stmt.where(WorkOrder.cell_no == cell_no)
    if unassigned:
        stmt = stmt.where(WorkOrder.cell_no.is_(None))
    return _out(db, db.scalars(stmt).all())


@router.get("/{wo_id}", response_model=WorkOrderOut)
def get_work_order(wo_id: int, db: DbDep) -> WorkOrderOut:
    return _out(db, [_get(db, wo_id)])[0]


@router.post("/{wo_id}/assign", response_model=WorkOrderOut)
def assign(wo_id: int, body: AssignIn, db: DbDep, actor: ActorDep) -> WorkOrderOut:
    """설비 배정(디스패치) · 순서 변경. 진행 중 · 완료된 작업오더는 설비를 바꿀 수 없습니다."""
    wo = _get(db, wo_id)
    if wo.status != WorkOrderStatus.WAITING and body.cell_no != wo.cell_no:
        raise HTTPException(409, f"대기 상태에서만 설비를 바꿀 수 있습니다: {wo.status}")
    wo.cell_no = body.cell_no
    if body.seq is not None:
        wo.seq = body.seq
    if body.planned_start is not None:
        wo.planned_start = body.planned_start
    if body.planned_end is not None:
        wo.planned_end = body.planned_end
    write_audit(db, SERVICE, actor, "work_order.assign", wo.wo_no,
                body.model_dump(mode="json"))
    db.commit()
    return _out(db, [wo])[0]


@router.post("", response_model=WorkOrderOut, status_code=201)
def create_work_order(
    body: WorkOrderCreate, db: DbDep, actor: ActorDep, response: Response
) -> WorkOrderOut:
    """plan_no 가 같은 작업오더가 이미 있으면 새로 만들지 않고 그대로 반환합니다(200)."""
    if body.plan_no:
        existing = db.scalar(select(WorkOrder).where(WorkOrder.plan_no == body.plan_no))
        if existing is not None:
            response.status_code = 200
            return _out(db, [existing])[0]
    item = get_item_by_code(db, body.item_code)
    wo = WorkOrder(
        wo_no=tmp_no(),
        plan_no=body.plan_no,
        item_id=item.id,
        target_qty=body.target_qty,
        status=WorkOrderStatus.WAITING,
        cell_no=body.cell_no,
        seq=body.seq,
        priority=body.priority,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
    )
    db.add(wo)
    db.flush()
    wo.wo_no = final_no("WO", wo.id)
    write_audit(db, SERVICE, actor, "work_order.create", wo.wo_no, body.model_dump(mode="json"))
    db.commit()
    return _out(db, [wo])[0]


def _transition(
    db: DbDep, actor: str, wo_id: int, allowed: set[WorkOrderStatus], to: WorkOrderStatus
) -> WorkOrderOut:
    wo = _get(db, wo_id)
    if wo.status not in allowed:
        raise HTTPException(409, f"현재 상태({wo.status})에서는 {to} 로 바꿀 수 없습니다.")
    now = datetime.now(UTC)
    if to == WorkOrderStatus.RUNNING:
        wo.started_at = now
    else:
        wo.completed_at = now
    wo.status = to
    operations_on_status(db, wo)
    write_audit(db, SERVICE, actor, f"work_order.{to.lower()}", wo.wo_no, {})
    db.commit()
    return _out(db, [wo])[0]


@router.post("/{wo_id}/start", response_model=WorkOrderOut)
def start(wo_id: int, db: DbDep, actor: ActorDep, cell_no: int | None = None) -> WorkOrderOut:
    """작업 시작. cell_no 를 주면 그 설비에서 시작(미배정이면 배정, 다른 설비에 배정돼 있으면 409)."""
    if cell_no is not None:
        wo = _get(db, wo_id)
        if wo.cell_no is not None and wo.cell_no != cell_no:
            raise HTTPException(409, f"설비 #{wo.cell_no} 에 배정된 작업오더입니다.")
        wo.cell_no = cell_no
    return _transition(db, actor, wo_id, {WorkOrderStatus.WAITING}, WorkOrderStatus.RUNNING)


@router.post("/{wo_id}/complete", response_model=WorkOrderOut)
def complete(wo_id: int, db: DbDep, actor: ActorDep) -> WorkOrderOut:
    return _transition(db, actor, wo_id, {WorkOrderStatus.RUNNING}, WorkOrderStatus.COMPLETED)


@router.post("/{wo_id}/abort", response_model=WorkOrderOut)
def abort(wo_id: int, db: DbDep, actor: ActorDep) -> WorkOrderOut:
    allowed = {WorkOrderStatus.WAITING, WorkOrderStatus.RUNNING}
    return _transition(db, actor, wo_id, allowed, WorkOrderStatus.ABORTED)
