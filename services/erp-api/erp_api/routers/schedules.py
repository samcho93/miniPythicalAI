"""생산계획서(일자별 계획 문서): 작성 · 불러오기(예제 · 수주 · 파일) · 편집 저장 · 설비 배정 · 확정 ·
생산 시작.

흐름: DRAFT(편집) → [배정 재계산] → CONFIRMED(생산 계획 완료) → RELEASED(생산 시작 = MES 작업지시 전송)
- 배정: factory_common.planning.allocate — 설비 몇 대를 돌리고 설비별로 무엇을 얼마나 · 어떤 순서로.
- 생산 시작: 배정의 작업(job)마다 MES 작업지시(설비 · 순서 · 계획 시각 포함). MES 는 plan_no 기준 멱등.
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from erp_api.routers.production_orders import (
    ReleaseIn,
    availability,
    create_for_plan,
    download_to_mes,
    mark_released,
    shortage_error,
)
from erp_api.service import SERVICE, get_item_by_code
from factory_common.api import ActorDep, DbDep, PeerDep, final_no, tmp_no, write_audit
from factory_common.cells import COLORS, MAX_CELLS, color_of_item, product_code
from factory_common.contracts import OrderSplit
from factory_common.enums import OrderStatus, PlanStatus, ProductionOrderStatus, ScheduleStatus
from factory_common.lineconfig import load_line_config
from factory_common.models import (
    Item,
    ProductionOrder,
    ProductionPlan,
    ProductionSchedule,
    SalesOrder,
    SalesOrderLine,
)
from factory_common.planning import Demand, allocate, box_cycle_s

router = APIRouter(prefix="/schedules", tags=["schedules"])
FORMAT = "minifactory.schedule.v1"
SHIFT_START = time(9, 0)  # 다른 날 계획의 시작 시각(현지). 오늘 계획은 지금부터


# --- 스키마 --------------------------------------------------------------------
class ScheduleLineIn(BaseModel):
    item_code: str
    qty: int = Field(gt=0, le=100_000, description="박스")
    priority: int = Field(default=3, ge=1, le=5)
    due_date: date | None = None
    sales_order_line_id: int | None = None


class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    plan_date: date | None = None
    shift_hours: float = Field(default=8.0, gt=0, le=24)
    cell_count: int | None = Field(default=None, ge=1, le=MAX_CELLS,
                                   description="고정 설비 수(없으면 자동)")
    changeover_min: float = Field(default=5.0, ge=0, le=120)
    note: str | None = Field(default=None, max_length=2000)
    source: Literal["MANUAL", "EXAMPLE", "AI", "IMPORT", "ORDERS"] = "MANUAL"
    lines: list[ScheduleLineIn] = Field(min_length=1, max_length=50)


class AllocateIn(BaseModel):
    cell_count: int | None = Field(default=None, ge=1, le=MAX_CELLS)
    changeover_min: float | None = Field(default=None, ge=0, le=120)
    shift_hours: float | None = Field(default=None, gt=0, le=24)


class FromOrdersIn(BaseModel):
    order_ids: list[int] | None = None
    name: str | None = None
    plan_date: date | None = None


class ScheduleExport(BaseModel):
    """파일 저장 · 불러오기 형식."""

    format: str = FORMAT
    name: str
    plan_date: date | None = None
    shift_hours: float = 8.0
    cell_count: int | None = None
    changeover_min: float = 5.0
    note: str | None = None
    lines: list[ScheduleLineIn]


# --- 예제 ----------------------------------------------------------------------
EXAMPLES: dict[str, dict[str, Any]] = {
    "single": {
        "name": "예제 1 · 단일 색(화이트 20박스)",
        "description": "설비 1대로 충분한 가장 단순한 계획",
        "shift_hours": 8, "lines": [("WHT", 20, 3, 1)],
    },
    "two_colors": {
        "name": "예제 2 · 2색 동시 생산",
        "description": "레드 · 블루 두 색 → 설비 2대가 각자 한 색씩",
        "shift_hours": 8, "lines": [("RED", 30, 2, 1), ("BLU", 25, 3, 2)],
    },
    "four_colors": {
        "name": "예제 3 · 4색 풀가동",
        "description": "색 4종 → 설비 4대 모두 가동",
        "shift_hours": 8,
        "lines": [("WHT", 20, 3, 2), ("RED", 25, 2, 1), ("YEL", 20, 3, 2), ("GRN", 15, 4, 3)],
    },
    "five_colors_rush": {
        "name": "예제 4 · 5색 + 긴급 주문",
        "description": "색 5종 → 설비 4대 중 1대는 품목 전환(색 교체), 긴급(우선순위 1) 먼저",
        "shift_hours": 8,
        "lines": [("WHT", 15, 3, 2), ("RED", 20, 1, 0), ("YEL", 15, 3, 2), ("GRN", 10, 4, 3),
                  ("BLU", 15, 3, 2)],
    },
    "big_single": {
        "name": "예제 5 · 대량 단일 색(설비 분할)",
        "description": "레드 120박스를 가용 6분 안에 → 한 색을 여러 설비로 나눠 생산",
        "shift_hours": 0.1, "lines": [("RED", 120, 2, 0)],
    },
}


# --- 공통 ----------------------------------------------------------------------
def _get(db: Session, sid: int) -> ProductionSchedule:
    sc = db.get(ProductionSchedule, sid)
    if sc is None:
        raise HTTPException(404, "생산계획서를 찾을 수 없습니다.")
    return sc


def _start_at(plan_date: date) -> datetime:
    """계획 시작 시각(UTC): 오늘 계획은 지금부터, 다른 날은 그날 09:00(현지)."""
    local = datetime.now().astimezone()
    if plan_date <= local.date():
        return local.astimezone(UTC)
    return datetime.combine(plan_date, SHIFT_START, tzinfo=local.tzinfo).astimezone(UTC)


def _allocation(db: Session, sc: ProductionSchedule, cell_count: int | None,
                changeover_min: float) -> dict[str, Any]:
    items = {i.id: i for i in db.scalars(select(Item))}
    demands = [Demand(item_code=items[p.item_id].code, qty=p.planned_qty, priority=p.priority,
                      due_date=p.due_date, ref=p.plan_no) for p in sc.plans]
    alloc = allocate(demands, cycle_s=box_cycle_s(load_line_config()),
                     shift_hours=sc.shift_hours, cell_count=cell_count,
                     changeover_min=changeover_min)
    out = alloc.to_dict()
    out.update(cell_count=cell_count, changeover_min=changeover_min,
               start_at=_start_at(sc.plan_date).isoformat())
    return out


def _out(db: Session, sc: ProductionSchedule) -> dict[str, Any]:
    items = {i.id: i for i in db.scalars(select(Item))}
    so_lines = {ln.id: ln for ln in db.scalars(select(SalesOrderLine).where(
        SalesOrderLine.id.in_({p.sales_order_line_id for p in sc.plans
                               if p.sales_order_line_id})))}
    orders = {o.id: o.order_no for o in db.scalars(select(SalesOrder).where(
        SalesOrder.id.in_({ln.sales_order_id for ln in so_lines.values()})))}
    lines = []
    for p in sc.plans:
        it = items[p.item_id]
        color = color_of_item(it.code)
        so = so_lines.get(p.sales_order_line_id or -1)
        lines.append({
            "plan_id": p.id, "plan_no": p.plan_no, "item_code": it.code, "item_name": it.name,
            "color": color, "hex": COLORS[color].hex if color else None,
            "qty": p.planned_qty, "produced_qty": p.produced_qty, "priority": p.priority,
            "due_date": p.due_date.isoformat() if p.due_date else None,
            "sales_order_line_id": p.sales_order_line_id,
            "order_no": orders.get(so.sales_order_id) if so else None,
            "status": p.status, "work_order_no": p.work_order_no,
            "work_order_nos": p.work_order_nos or [],
        })
    return {
        "id": sc.id, "schedule_no": sc.schedule_no, "name": sc.name,
        "plan_date": sc.plan_date.isoformat(), "status": sc.status,
        "shift_hours": sc.shift_hours, "source": sc.source, "note": sc.note,
        "created_by": sc.created_by, "created_at": sc.created_at.isoformat(),
        "released_at": sc.released_at.isoformat() if sc.released_at else None,
        "allocation": sc.allocation, "lines": lines,
        "total_qty": sum(ln["qty"] for ln in lines),
        "produced_qty": sum(ln["produced_qty"] for ln in lines),
    }


def _set_lines(db: Session, sc: ProductionSchedule, lines: list[ScheduleLineIn]) -> None:
    for p in list(sc.plans):
        db.delete(p)
    db.flush()
    for ln in lines:
        item = get_item_by_code(db, ln.item_code)
        if ln.sales_order_line_id is not None and db.get(
                SalesOrderLine, ln.sales_order_line_id) is None:
            raise HTTPException(404, f"수주 라인을 찾을 수 없습니다: {ln.sales_order_line_id}")
        p = ProductionPlan(plan_no=tmp_no(), schedule_id=sc.id, item_id=item.id,
                           planned_qty=ln.qty, priority=ln.priority, due_date=ln.due_date,
                           sales_order_line_id=ln.sales_order_line_id, status=PlanStatus.DRAFT)
        db.add(p)
        db.flush()
        p.plan_no = final_no("PP", p.id)
    db.refresh(sc)


def _create(db: Session, actor: str, body: ScheduleIn) -> ProductionSchedule:
    sc = ProductionSchedule(
        schedule_no=tmp_no(), name=body.name, plan_date=body.plan_date or date.today(),
        status=ScheduleStatus.DRAFT, shift_hours=body.shift_hours, source=body.source,
        note=body.note, created_by=actor)
    db.add(sc)
    db.flush()
    sc.schedule_no = final_no("PS", sc.id)
    _set_lines(db, sc, body.lines)
    sc.allocation = _allocation(db, sc, body.cell_count, body.changeover_min)
    write_audit(db, SERVICE, actor, "schedule.create", sc.schedule_no,
                body.model_dump(mode="json"))
    db.commit()
    return sc


# --- 조회 · 작성 ------------------------------------------------------------------
@router.get("")
def list_schedules(db: DbDep, status: ScheduleStatus | None = None,
                   limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(ProductionSchedule).order_by(ProductionSchedule.id.desc()).limit(
        min(max(limit, 1), 200))
    if status:
        stmt = stmt.where(ProductionSchedule.status == status)
    return [_out(db, sc) for sc in db.scalars(stmt)]


@router.get("/examples")
def examples() -> list[dict[str, Any]]:
    return [{"key": k, "name": v["name"], "description": v["description"],
             "shift_hours": v["shift_hours"],
             "lines": [{"item_code": product_code(c), "color": c, "qty": q, "priority": p,
                        "due_in_days": d} for c, q, p, d in v["lines"]]}
            for k, v in EXAMPLES.items()]


@router.post("/examples/{key}", status_code=201)
def load_example(key: str, db: DbDep, actor: ActorDep,
                 plan_date: date | None = None) -> dict[str, Any]:
    """예제를 불러와 새 생산계획서(DRAFT)로 만듭니다(납기는 계획일 기준 상대일)."""
    ex = EXAMPLES.get(key)
    if ex is None:
        raise HTTPException(404, "없는 예제입니다.")
    day = plan_date or date.today()
    body = ScheduleIn(name=ex["name"], plan_date=day, shift_hours=ex["shift_hours"],
                      source="EXAMPLE", note=ex["description"], lines=[
                          ScheduleLineIn(item_code=product_code(c), qty=q, priority=p,
                                         due_date=day + timedelta(days=d))
                          for c, q, p, d in ex["lines"]])
    return _out(db, _create(db, actor, body))


@router.post("/from-orders", status_code=201)
def from_orders(body: FromOrdersIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """미출고 수주 라인(남은 수량 = 수주 − 출고 − 진행 중 계획)으로 계획서를 만듭니다."""
    stmt = select(SalesOrder).where(SalesOrder.status != OrderStatus.SHIPPED)
    if body.order_ids:
        stmt = stmt.where(SalesOrder.id.in_(body.order_ids))
    planned: dict[int, int] = {}
    for p in db.scalars(select(ProductionPlan).where(
            ProductionPlan.sales_order_line_id.is_not(None),
            ProductionPlan.status != PlanStatus.COMPLETED)):
        if p.sales_order_line_id is not None:
            planned[p.sales_order_line_id] = planned.get(p.sales_order_line_id, 0) + \
                max(0, p.planned_qty - p.produced_qty)
    items = {i.id: i for i in db.scalars(select(Item))}
    lines: list[ScheduleLineIn] = []
    for order in db.scalars(stmt.order_by(SalesOrder.priority, SalesOrder.due_date)):
        for ln in order.lines:
            remain = ln.qty - ln.shipped_qty - planned.get(ln.id, 0)
            if remain > 0:
                lines.append(ScheduleLineIn(item_code=items[ln.item_id].code, qty=remain,
                                            priority=order.priority, due_date=order.due_date,
                                            sales_order_line_id=ln.id))
    if not lines:
        raise HTTPException(409, "계획할 미출고 수주 수량이 없습니다.")
    day = body.plan_date or date.today()
    name = body.name or f"{day:%m/%d} 수주 기준 생산계획"
    return _out(db, _create(db, actor, ScheduleIn(name=name, plan_date=day, source="ORDERS",
                                                  lines=lines)))


@router.post("", status_code=201)
def create_schedule(body: ScheduleIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    return _out(db, _create(db, actor, body))


@router.post("/import", status_code=201)
def import_schedule(body: ScheduleExport, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """파일(내보내기 형식 JSON)에서 불러와 새 계획서(DRAFT)로 저장합니다."""
    if body.format != FORMAT:
        raise HTTPException(422, f"지원하지 않는 형식입니다: {body.format}")
    return _out(db, _create(db, actor, ScheduleIn(
        name=body.name, plan_date=body.plan_date, shift_hours=body.shift_hours,
        cell_count=body.cell_count, changeover_min=body.changeover_min, note=body.note,
        source="IMPORT", lines=body.lines)))


@router.get("/{sid}")
def get_schedule(sid: int, db: DbDep) -> dict[str, Any]:
    return _out(db, _get(db, sid))


@router.get("/{sid}/export", response_model=ScheduleExport)
def export_schedule(sid: int, db: DbDep) -> ScheduleExport:
    sc = _get(db, sid)
    items = {i.id: i.code for i in db.scalars(select(Item))}
    alloc = sc.allocation or {}
    return ScheduleExport(
        name=sc.name, plan_date=sc.plan_date, shift_hours=sc.shift_hours,
        cell_count=alloc.get("cell_count"), changeover_min=alloc.get("changeover_min", 5.0),
        note=sc.note, lines=[ScheduleLineIn(
            item_code=items[p.item_id], qty=p.planned_qty, priority=p.priority,
            due_date=p.due_date, sales_order_line_id=p.sales_order_line_id) for p in sc.plans])


@router.put("/{sid}")
def update_schedule(sid: int, body: ScheduleIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """편집 저장(DRAFT · CONFIRMED). 확정된 계획을 고치면 다시 DRAFT 가 됩니다."""
    sc = _get(db, sid)
    if sc.status not in (ScheduleStatus.DRAFT, ScheduleStatus.CONFIRMED):
        raise HTTPException(409, f"생산이 시작된 계획은 고칠 수 없습니다: {sc.status}")
    sc.name, sc.plan_date, sc.shift_hours, sc.note = (
        body.name, body.plan_date or sc.plan_date, body.shift_hours, body.note)
    sc.status = ScheduleStatus.DRAFT
    _set_lines(db, sc, body.lines)
    sc.allocation = _allocation(db, sc, body.cell_count, body.changeover_min)
    write_audit(db, SERVICE, actor, "schedule.update", sc.schedule_no,
                body.model_dump(mode="json"))
    db.commit()
    return _out(db, sc)


@router.post("/{sid}/allocate")
def reallocate(sid: int, body: AllocateIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """설비 배정 다시 계산(설비 수 고정 · 전환 시간 · 가용 시간 바꾸기)."""
    sc = _get(db, sid)
    if sc.status not in (ScheduleStatus.DRAFT, ScheduleStatus.CONFIRMED):
        raise HTTPException(409, f"생산이 시작된 계획은 다시 배정할 수 없습니다: {sc.status}")
    prev = sc.allocation or {}
    if body.shift_hours is not None:
        sc.shift_hours = body.shift_hours
    co = body.changeover_min if body.changeover_min is not None else \
        float(prev.get("changeover_min", 5.0))
    sc.allocation = _allocation(db, sc, body.cell_count, co)
    write_audit(db, SERVICE, actor, "schedule.allocate", sc.schedule_no,
                body.model_dump(mode="json"))
    db.commit()
    return _out(db, sc)


@router.post("/{sid}/confirm")
def confirm(sid: int, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """생산 계획 완료(검토 끝 · 확정). 아직 MES 로 보내지 않습니다."""
    sc = _get(db, sid)
    if sc.status != ScheduleStatus.DRAFT:
        raise HTTPException(409, f"작성 중인 계획만 확정할 수 있습니다: {sc.status}")
    sc.status = ScheduleStatus.CONFIRMED
    write_audit(db, SERVICE, actor, "schedule.confirm", sc.schedule_no, {})
    db.commit()
    return _out(db, sc)


@router.post("/{sid}/release")
def release(sid: int, db: DbDep, actor: ActorDep, mes: PeerDep,
            body: ReleaseIn | None = None) -> dict[str, Any]:
    """생산 시작(ERP 릴리스): 계획 줄마다 생산오더 → 자재 가용성(ATP) 확인 · 예약 → MES 다운로드.

    MES 는 생산오더의 배정안(split: 설비 · 순서 · 계획 시각)대로 작업지시를 만듭니다.
    pro_no · split.key 기준 멱등이라 재시도해도 안전합니다. 자재가 부족하면 409(MATERIAL_SHORTAGE).
    """
    allow = body.allow_shortage if body else False
    sc = _get(db, sid)
    if sc.status not in (ScheduleStatus.DRAFT, ScheduleStatus.CONFIRMED):
        raise HTTPException(409, f"이미 시작했거나 끝난 계획입니다: {sc.status}")
    alloc = sc.allocation or _allocation(db, sc, None, 5.0)
    start = (datetime.fromisoformat(alloc["start_at"]) if alloc.get("start_at")
             else _start_at(sc.plan_date))
    pros = {p.plan_no: create_for_plan(db, p, actor) for p in sc.plans}
    atp = availability(db, list(pros.values()))
    if not atp["ok"] and not allow:
        db.commit()  # 생성된 생산오더(CREATED)는 남겨 둡니다(자재 입고 후 다시 릴리스)
        raise shortage_error(atp)
    splits: dict[str, list[OrderSplit]] = {k: [] for k in pros}
    for c in alloc["cells"]:
        for j in c["jobs"]:
            ref = j["ref"]
            key = ref if j.get("parts", 1) == 1 else f"{ref}-{j['part']}"
            splits[ref].append(OrderSplit(
                key=key, qty=j["qty"], cell_no=c["cell"], seq=j["seq"],
                planned_start=start + timedelta(minutes=j["start_min"]),
                planned_end=start + timedelta(minutes=j["end_min"])))
    pro_nos = {k: p.pro_no for k, p in pros.items()}
    db.commit()  # 서비스 간 호출 동안 DB 트랜잭션을 열어 두지 않습니다.
    created: dict[str, list[str]] = {}
    for plan_no, pro_no in pro_nos.items():
        pro = db.scalar(select(ProductionOrder).where(ProductionOrder.pro_no == pro_no))
        assert pro is not None
        if pro.status != ProductionOrderStatus.CREATED:
            created[plan_no] = list(pro.work_order_nos or [])
            continue
        wos = download_to_mes(mes, db, pro, splits[plan_no], actor)
        mark_released(db, pro, wos, atp, actor, forced=not atp["ok"])
        db.commit()
        created[plan_no] = wos
    sc = _get(db, sid)
    used: dict[str, int] = {}
    for job in (j for c in alloc["cells"] for j in c["jobs"]):  # splits 와 같은 순서
        ref = job["ref"]
        nos = created.get(ref, [])
        k = used.get(ref, 0)
        if k < len(nos):
            job["work_order_no"] = nos[k]
        used[ref] = k + 1
    sc.allocation = {**alloc}
    sc.status = ScheduleStatus.RELEASED
    sc.released_at = datetime.now(UTC)
    write_audit(db, SERVICE, actor, "schedule.release", sc.schedule_no,
                {"production_orders": pro_nos, "work_orders": created,
                 "cells_used": alloc.get("cells_used"), "atp_ok": atp["ok"]})
    db.commit()
    return _out(db, sc)


@router.delete("/{sid}", status_code=204)
def delete_schedule(sid: int, db: DbDep, actor: ActorDep) -> None:
    sc = _get(db, sid)
    if sc.status not in (ScheduleStatus.DRAFT, ScheduleStatus.CONFIRMED):
        raise HTTPException(409, "생산이 시작된 계획은 삭제할 수 없습니다(MES 작업지시로 관리).")
    for p in list(sc.plans):
        db.delete(p)
    write_audit(db, SERVICE, actor, "schedule.delete", sc.schedule_no, {})
    db.delete(sc)
    db.commit()

