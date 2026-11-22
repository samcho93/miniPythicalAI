"""생산 실적, LOT·계보, 품질 기록."""

from collections.abc import Sequence
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_common.api import ActorDep, DbDep, PeerDep, write_audit
from factory_common.contracts import GoodsMovement, ProductionConfirmationIn, ProductionReceipt
from factory_common.enums import InspectionDecision, LotType, WorkOrderStatus
from factory_common.models import (
    InspectionLot,
    Item,
    Lot,
    LotGenealogy,
    ProductionResult,
    QualityRecord,
)
from mes_api.routers.production_orders import (
    add_operation_qty,
    goods_movements,
    inspect_crate,
    operations_on_status,
)
from mes_api.schemas import (
    LotIn,
    LotNode,
    LotOut,
    LotTrace,
    QualityIn,
    QualityOut,
    ResultIn,
    ResultOut,
)
from mes_api.service import (
    SERVICE,
    ensure_lot_no_free,
    get_item_by_code,
    get_lot_by_no,
    get_work_order_by_no,
)

router = APIRouter()


# --- 실적 --------------------------------------------------------------------
def _result_out(res: ProductionResult, insp: InspectionLot | None = None) -> ResultOut:
    return ResultOut(
        inspection=insp.decision if insp else None,
        insp_no=insp.insp_no if insp else None,
        id=res.id,
        work_order_no=res.work_order.wo_no,
        work_order_status=res.work_order.status,
        lot_no=res.lot.lot_no,
        good_qty=res.good_qty,
        defect_qty=res.defect_qty,
        erp_synced=res.erp_synced,
        created_at=res.created_at,
    )


def _sync_to_erp(db: Session, erp: httpx.Client, res: ProductionResult, actor: str) -> None:
    """실적을 ERP 생산 입고로 반영합니다. 실패하면 erp_synced=False 로 남아 재시도 대상이 됩니다.

    ERP 쪽이 lot_no 기준 멱등이므로 여러 번 호출해도 재고가 중복 반영되지 않습니다.
    """
    wo = res.work_order
    if wo.pro_no:  # ERP 생산오더 작업지시: 실적 확인(자재 출고 · 완제품 입고 · 검사 판정)
        _confirm_to_erp(db, erp, res, actor)
        return
    if res.good_qty > 0:
        item = db.get(Item, wo.item_id)
        assert item is not None
        payload = ProductionReceipt(
            item_code=item.code,
            qty=res.good_qty,
            lot_no=res.lot.lot_no,
            work_order_no=wo.wo_no,
            work_order_completed=wo.status == WorkOrderStatus.COMPLETED,
        )
        db.commit()  # 서비스 간 호출 동안 DB 트랜잭션을 열어 두지 않습니다.
        try:
            resp = erp.post(
                "/api/erp/inventory/production-receipts",
                json=payload.model_dump(),
                headers={"X-Actor": actor},
            )
        except httpx.HTTPError:
            return
        if resp.status_code >= 300:
            return
    res.erp_synced = True
    db.commit()


def _confirm_to_erp(db: Session, erp: httpx.Client, res: ProductionResult, actor: str) -> None:
    wo = res.work_order
    item = db.get(Item, wo.item_id)
    assert item is not None
    insp = db.scalar(select(InspectionLot).where(InspectionLot.lot_no == res.lot.lot_no))
    accept = insp is None or insp.decision == InspectionDecision.ACCEPT
    scrap_pieces = 0
    q = db.scalar(select(QualityRecord).where(QualityRecord.lot_id == res.lot_id,
                                              QualityRecord.defect_code == "MISSED_PICK"))
    if q is not None:
        scrap_pieces = q.qty
    payload = ProductionConfirmationIn(
        pro_no=str(wo.pro_no), wo_no=wo.wo_no, lot_no=res.lot.lot_no,
        yield_qty=res.good_qty if accept else 0, scrap_qty=0 if accept else res.good_qty,
        movements=[GoodsMovement(**m) for m in goods_movements(
            db, wo, item.code, res.good_qty, accept, scrap_pieces)],
        inspection=insp.decision if insp else None,
        final=wo.status == WorkOrderStatus.COMPLETED)
    db.commit()  # 서비스 간 호출 동안 DB 트랜잭션을 열어 두지 않습니다.
    try:
        resp = erp.post("/api/erp/production-orders/confirmations",
                        json=payload.model_dump(mode="json"), headers={"X-Actor": actor})
    except httpx.HTTPError:
        return
    if resp.status_code >= 300:
        return
    res.erp_synced = True
    db.commit()


@router.get("/results", response_model=list[ResultOut], tags=["results"])
def list_results(
    db: DbDep, work_order_no: str | None = None, erp_synced: bool | None = None
) -> list[ResultOut]:
    stmt = select(ProductionResult).order_by(ProductionResult.id.desc())
    if work_order_no:
        stmt = stmt.where(
            ProductionResult.work_order_id == get_work_order_by_no(db, work_order_no).id
        )
    if erp_synced is not None:
        stmt = stmt.where(ProductionResult.erp_synced == erp_synced)
    return [_result_out(r) for r in db.scalars(stmt)]


@router.post("/results", response_model=ResultOut, status_code=201, tags=["results"])
def create_result(body: ResultIn, db: DbDep, actor: ActorDep, erp: PeerDep) -> ResultOut:
    wo = get_work_order_by_no(db, body.work_order_no)
    if wo.status != WorkOrderStatus.RUNNING:
        raise HTTPException(409, f"진행 중인 작업오더가 아닙니다: {wo.status}")

    seq = (
        db.scalar(
            select(func.count())
            .select_from(ProductionResult)
            .where(ProductionResult.work_order_id == wo.id)
        )
        or 0
    ) + 1
    lot_no = body.lot_no or f"CR-{wo.wo_no}-{seq:03d}"
    ensure_lot_no_free(db, lot_no)
    lot = Lot(
        lot_no=lot_no, lot_type=LotType.CRATE, item_id=wo.item_id,
        work_order_id=wo.id, qty=body.good_qty,
    )
    db.add(lot)
    db.flush()
    for child_in in body.child_lots:
        ensure_lot_no_free(db, child_in.lot_no)
        child = Lot(
            lot_no=child_in.lot_no, lot_type=child_in.lot_type, item_id=wo.item_id,
            work_order_id=wo.id, qty=child_in.qty,
        )
        db.add(child)
        db.flush()
        db.add(LotGenealogy(parent_lot_id=lot.id, child_lot_id=child.id))

    res = ProductionResult(
        work_order=wo, lot=lot, good_qty=body.good_qty, defect_qty=body.defect_qty,
        started_at=body.started_at, ended_at=body.ended_at or datetime.now(UTC),
    )
    db.add(res)
    if body.scrap_pieces:  # 픽 실패 폐기(공작물): 검사 · 자재 폐기 계산에 씁니다
        db.add(QualityRecord(work_order_id=wo.id, lot_id=lot.id, defect_code="MISSED_PICK",
                             qty=body.scrap_pieces,
                             detail={"source": "REJECT_SENSOR", "unit": "pieces"}))
    if body.defect_qty:
        db.add(
            QualityRecord(
                work_order_id=wo.id, lot_id=lot.id,
                defect_code=body.defect_code or "UNSPECIFIED", qty=body.defect_qty,
            )
        )
    wo.good_qty += body.good_qty
    wo.defect_qty += body.defect_qty
    if wo.good_qty >= wo.target_qty:
        wo.status = WorkOrderStatus.COMPLETED
        wo.completed_at = datetime.now(UTC)
    item = db.get(Item, wo.item_id)
    assert item is not None
    add_operation_qty(db, wo, body.good_qty)
    operations_on_status(db, wo)
    insp = inspect_crate(db, wo, item.code, lot_no, body.good_qty,
                         [c.qty for c in body.child_lots if c.lot_type == LotType.BOX],
                         body.scrap_pieces) if body.good_qty else None
    write_audit(db, SERVICE, actor, "result.create", lot_no, body.model_dump(mode="json"))
    db.commit()

    _sync_to_erp(db, erp, res, actor)
    return _result_out(res, insp)


@router.post("/results/{result_id}/sync", response_model=ResultOut, tags=["results"])
def retry_sync(result_id: int, db: DbDep, actor: ActorDep, erp: PeerDep) -> ResultOut:
    """ERP 반영에 실패한 실적을 다시 전송합니다."""
    res = db.get(ProductionResult, result_id)
    if res is None:
        raise HTTPException(404, "실적을 찾을 수 없습니다.")
    if not res.erp_synced:
        _sync_to_erp(db, erp, res, actor)
    return _result_out(res)


# --- LOT ---------------------------------------------------------------------
@router.get("/lots", response_model=list[LotOut], tags=["lots"])
def list_lots(db: DbDep, lot_type: LotType | None = None, limit: int = 200) -> Sequence[Lot]:
    stmt = select(Lot).order_by(Lot.id.desc()).limit(min(max(limit, 1), 1000))
    if lot_type:
        stmt = stmt.where(Lot.lot_type == lot_type)
    return db.scalars(stmt).all()


@router.post("/lots", response_model=LotOut, status_code=201, tags=["lots"])
def create_lot(body: LotIn, db: DbDep, actor: ActorDep) -> Lot:
    """공작물·박스 LOT 등록 (시뮬레이터·게이트웨이용). parent_lot_no 로 계보를 연결합니다."""
    ensure_lot_no_free(db, body.lot_no)
    lot = Lot(
        lot_no=body.lot_no,
        lot_type=body.lot_type,
        qty=body.qty,
        item_id=get_item_by_code(db, body.item_code).id if body.item_code else None,
        work_order_id=(
            get_work_order_by_no(db, body.work_order_no).id if body.work_order_no else None
        ),
    )
    db.add(lot)
    db.flush()
    if body.parent_lot_no:
        parent = get_lot_by_no(db, body.parent_lot_no)
        db.add(LotGenealogy(parent_lot_id=parent.id, child_lot_id=lot.id))
    write_audit(db, SERVICE, actor, "lot.create", body.lot_no, body.model_dump())
    db.commit()
    return lot


def _node(db: Session, lot: Lot, seen: set[int]) -> LotNode:
    seen.add(lot.id)
    children = db.scalars(
        select(Lot)
        .join(LotGenealogy, LotGenealogy.child_lot_id == Lot.id)
        .where(LotGenealogy.parent_lot_id == lot.id)
        .order_by(Lot.id)
    ).all()
    return LotNode(
        lot_no=lot.lot_no,
        lot_type=lot.lot_type,
        qty=lot.qty,
        children=[_node(db, c, seen) for c in children if c.id not in seen],
    )


@router.get("/lots/{lot_no}/trace", response_model=LotTrace, tags=["lots"])
def trace_lot(lot_no: str, db: DbDep) -> LotTrace:
    """공작물 → 박스 → 적재함 양방향 추적. 출고 연결은 ERP shipment_line.lot_no 로 조회합니다."""
    lot = get_lot_by_no(db, lot_no)
    ancestors: list[LotNode] = []
    visited = {lot.id}
    frontier = [lot.id]
    while frontier:
        parents = db.scalars(
            select(Lot)
            .join(LotGenealogy, LotGenealogy.parent_lot_id == Lot.id)
            .where(LotGenealogy.child_lot_id.in_(frontier))
        ).all()
        frontier = []
        for p in parents:
            if p.id not in visited:
                visited.add(p.id)
                frontier.append(p.id)
                ancestors.append(LotNode(lot_no=p.lot_no, lot_type=p.lot_type, qty=p.qty))
    return LotTrace(ancestors=ancestors, lot=_node(db, lot, set()))


# --- 품질 --------------------------------------------------------------------
@router.get("/quality", response_model=list[QualityOut], tags=["quality"])
def list_quality(db: DbDep, limit: int = 200) -> Sequence[QualityRecord]:
    return db.scalars(
        select(QualityRecord).order_by(QualityRecord.id.desc()).limit(min(max(limit, 1), 1000))
    ).all()


@router.post("/quality", response_model=QualityOut, status_code=201, tags=["quality"])
def create_quality(body: QualityIn, db: DbDep, actor: ActorDep) -> QualityRecord:
    rec = QualityRecord(
        defect_code=body.defect_code,
        qty=body.qty,
        detail=body.detail,
        work_order_id=(
            get_work_order_by_no(db, body.work_order_no).id if body.work_order_no else None
        ),
        lot_id=get_lot_by_no(db, body.lot_no).id if body.lot_no else None,
    )
    db.add(rec)
    write_audit(db, SERVICE, actor, "quality.create", body.defect_code, body.model_dump())
    db.commit()
    return rec
