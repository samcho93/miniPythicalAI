"""MES 테이블 (CLAUDE.md 6.2)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factory_common.models.base import Base, now_col


class WorkOrder(Base):
    __tablename__ = "work_order"

    id: Mapped[int] = mapped_column(primary_key=True)
    wo_no: Mapped[str] = mapped_column(String(40), unique=True)
    plan_no: Mapped[str | None] = mapped_column(String(40), unique=True)  # ERP 생산계획 (멱등 키)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    target_qty: Mapped[int]
    good_qty: Mapped[int] = mapped_column(default=0)
    defect_qty: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.WorkOrderStatus
    cell_no: Mapped[int | None] = mapped_column(index=True)  # 배정 설비(1~4), None = 미배정
    seq: Mapped[int] = mapped_column(default=0)  # 설비 내 작업 순서
    priority: Mapped[int] = mapped_column(default=3)
    planned_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    planned_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = now_col()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ERP 생산오더에서 내려온 작업지시: 오더 번호 · 공정(라우팅) · BOM(실적 확인 때 자재 출고 계산)
    pro_no: Mapped[str | None] = mapped_column(String(40), index=True)
    routing_code: Mapped[str | None] = mapped_column(String(40))
    components: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)


class LineCell(Base):
    """설비(셀) 구성: 몇 대를 쓸지(active). 셀 수 변경 API 가 갱신합니다."""

    __tablename__ = "line_cell"

    cell_no: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    active: Mapped[bool] = mapped_column(default=False)
    product_item_code: Mapped[str | None] = mapped_column(String(40))  # 마지막 생산 품목(색)
    updated_at: Mapped[datetime] = now_col()


class Lot(Base):
    __tablename__ = "lot"

    id: Mapped[int] = mapped_column(primary_key=True)
    lot_no: Mapped[str] = mapped_column(String(60), unique=True)
    lot_type: Mapped[str] = mapped_column(String(20), index=True)  # enums.LotType
    item_id: Mapped[int | None] = mapped_column(ForeignKey("item.id"), index=True)
    work_order_id: Mapped[int | None] = mapped_column(ForeignKey("work_order.id"), index=True)
    qty: Mapped[int]
    created_at: Mapped[datetime] = now_col()


class LotGenealogy(Base):
    """LOT 계보. parent = 담는 쪽(적재함/박스), child = 담기는 쪽(박스/공작물)."""

    __tablename__ = "lot_genealogy"
    __table_args__ = (UniqueConstraint("parent_lot_id", "child_lot_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_lot_id: Mapped[int] = mapped_column(ForeignKey("lot.id"), index=True)
    child_lot_id: Mapped[int] = mapped_column(ForeignKey("lot.id"), index=True)


class ProductionResult(Base):
    __tablename__ = "production_result"

    id: Mapped[int] = mapped_column(primary_key=True)
    work_order_id: Mapped[int] = mapped_column(ForeignKey("work_order.id"), index=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey("lot.id"), index=True)
    good_qty: Mapped[int]
    defect_qty: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    erp_synced: Mapped[bool] = mapped_column(default=False, index=True)  # ERP 입고 반영 여부
    created_at: Mapped[datetime] = now_col()

    work_order: Mapped[WorkOrder] = relationship()
    lot: Mapped[Lot] = relationship()


class QualityRecord(Base):
    __tablename__ = "quality_record"

    id: Mapped[int] = mapped_column(primary_key=True)
    work_order_id: Mapped[int | None] = mapped_column(ForeignKey("work_order.id"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lot.id"), index=True)
    defect_code: Mapped[str] = mapped_column(String(40), index=True)
    qty: Mapped[int] = mapped_column(default=1)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # 검사값
    ts: Mapped[datetime] = now_col(index=True)


class Equipment(Base):
    __tablename__ = "equipment"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    equipment_type: Mapped[str] = mapped_column(String(40))
    line_id: Mapped[str] = mapped_column(String(40), index=True)
    state: Mapped[str] = mapped_column(String(20), default="IDLE")  # enums.EquipmentState


class EquipmentStateLog(Base):
    __tablename__ = "equipment_state_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    state: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(200))
    ts: Mapped[datetime] = now_col(index=True)


class Alarm(Base):
    __tablename__ = "alarm"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    code: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(20))  # enums.Severity
    message: Mapped[str] = mapped_column(String(200))
    raised_at: Mapped[datetime] = now_col(index=True)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MaintenanceOrder(Base):
    __tablename__ = "maintenance_order"

    id: Mapped[int] = mapped_column(primary_key=True)
    mo_no: Mapped[str] = mapped_column(String(40), unique=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.MaintenanceStatus
    source: Mapped[str] = mapped_column(String(40), default="MANUAL")  # MANUAL / PDM_ALERT
    description: Mapped[str] = mapped_column(String(400))
    created_at: Mapped[datetime] = now_col()
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# --- MES 기준정보(파일로 가져옴) ------------------------------------------------------
class WorkCenter(Base):
    """작업장: 설비(셀) × 공정 역할(투입 · 비전 · 픽 · 적재 · 출하)."""

    __tablename__ = "work_center"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    cell_no: Mapped[int | None] = mapped_column(index=True)
    role: Mapped[str] = mapped_column(String(20))  # FEED / VISION / PICK / LOAD / SHIP
    capacity_per_hour: Mapped[float] = mapped_column(default=0.0)  # 박스/시간
    active: Mapped[bool] = mapped_column(default=True)


class Routing(Base):
    """공정 순서(라우팅): 품목 패턴(FG-BOX4-*) → 공정[{op_no, name, role, std_time_s}]."""

    __tablename__ = "routing"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    item_patterns: Mapped[list[str]] = mapped_column(JSON)
    operations: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    version: Mapped[int] = mapped_column(default=1)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = now_col()


class ShiftCalendar(Base):
    """근무 달력: 근무일(1=월 … 7=일) · 근무조[{code, name, start, end, breaks}]."""

    __tablename__ = "shift_calendar"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    workdays: Mapped[list[int]] = mapped_column(JSON)
    shifts: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    is_default: Mapped[bool] = mapped_column(default=False)


class InspectionPlan(Base):
    """검사 계획: 품목 패턴 · 검사 단위(적재함) · 항목[{code, name, kind, target, lower, upper}]."""

    __tablename__ = "inspection_plan"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    item_patterns: Mapped[list[str]] = mapped_column(JSON)
    scope: Mapped[str] = mapped_column(String(20), default="CRATE")
    characteristics: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    active: Mapped[bool] = mapped_column(default=True)


class WoOperation(Base):
    """작업지시의 공정(라우팅 전개): 공정별 진행 수량 · 상태."""

    __tablename__ = "wo_operation"
    __table_args__ = (UniqueConstraint("work_order_id", "op_no"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    work_order_id: Mapped[int] = mapped_column(ForeignKey("work_order.id"), index=True)
    op_no: Mapped[int]
    name: Mapped[str] = mapped_column(String(80))
    work_center: Mapped[str | None] = mapped_column(String(40))
    std_time_s: Mapped[float] = mapped_column(default=0.0)  # 박스 1개 표준 시간
    status: Mapped[str] = mapped_column(String(20))  # enums.OperationStatus
    qty_done: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class InspectionLot(Base):
    """검사 LOT(적재함 단위): 검사 계획의 항목별 측정값 · 판정."""

    __tablename__ = "inspection_lot"

    id: Mapped[int] = mapped_column(primary_key=True)
    insp_no: Mapped[str] = mapped_column(String(40), unique=True)
    work_order_id: Mapped[int] = mapped_column(ForeignKey("work_order.id"), index=True)
    lot_no: Mapped[str] = mapped_column(String(60), index=True)
    plan_code: Mapped[str | None] = mapped_column(String(40))
    results: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    decision: Mapped[str] = mapped_column(String(20), index=True)  # enums.InspectionDecision
    created_at: Mapped[datetime] = now_col()
