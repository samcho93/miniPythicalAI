"""ERP 테이블 (CLAUDE.md 6.1). 수량은 정수(개/박스)입니다."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from factory_common.models.base import Base, now_col


class Item(Base):
    __tablename__ = "item"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    item_type: Mapped[str] = mapped_column(String(20))  # enums.ItemType
    uom: Mapped[str] = mapped_column(String(10), default="EA")
    color: Mapped[str | None] = mapped_column(String(10))  # 제품 색(cells.COLORS 키)
    unit_cost: Mapped[int] = mapped_column(default=0)  # 원(표준원가 · 판매 단가 기준)
    safety_stock: Mapped[int] = mapped_column(default=0)  # 안전재고
    lead_time_days: Mapped[int] = mapped_column(default=0)  # 구매 · 생산 리드타임
    created_at: Mapped[datetime] = now_col()


class Bom(Base):
    __tablename__ = "bom"
    __table_args__ = (UniqueConstraint("parent_item_id", "component_item_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    parent_item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    component_item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    qty_per: Mapped[int]  # 부모 1단위당 소요량


class Customer(Base):
    __tablename__ = "customer"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))


class SalesOrder(Base):
    __tablename__ = "sales_order"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(String(40), unique=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customer.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.OrderStatus
    due_date: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[int] = mapped_column(default=3)  # 1(긴급) ~ 5(낮음)
    customer_po: Mapped[str | None] = mapped_column(String(40), index=True)  # 고객 발주 번호
    created_at: Mapped[datetime] = now_col()

    lines: Mapped[list["SalesOrderLine"]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="SalesOrderLine.id"
    )


class SalesOrderLine(Base):
    __tablename__ = "sales_order_line"

    id: Mapped[int] = mapped_column(primary_key=True)
    sales_order_id: Mapped[int] = mapped_column(ForeignKey("sales_order.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    qty: Mapped[int]
    shipped_qty: Mapped[int] = mapped_column(default=0)
    unit_price: Mapped[int] = mapped_column(default=0)  # 원

    order: Mapped[SalesOrder] = relationship(back_populates="lines")


class Inventory(Base):
    __tablename__ = "inventory"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), unique=True)
    qty_on_hand: Mapped[int] = mapped_column(default=0)


class InventoryTxn(Base):
    """재고 증감 이력. qty 는 부호 있는 수량(+입고 / −출고)."""

    __tablename__ = "inventory_txn"

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    txn_type: Mapped[str] = mapped_column(String(20))  # enums.TxnType
    qty: Mapped[int]
    ref_type: Mapped[str | None] = mapped_column(String(40))
    ref_no: Mapped[str | None] = mapped_column(String(60), index=True)
    note: Mapped[str | None] = mapped_column(String(200))
    ts: Mapped[datetime] = now_col(index=True)


class ProductionSchedule(Base):
    """생산계획서(일자별 계획 문서): 계획 품목들 + 설비 배정안. 불러오기 · 편집 · 저장 · 확정 단위."""

    __tablename__ = "production_schedule"

    id: Mapped[int] = mapped_column(primary_key=True)
    schedule_no: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    plan_date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.ScheduleStatus
    shift_hours: Mapped[float] = mapped_column(default=8.0)  # 설비 1대당 가용 시간
    source: Mapped[str] = mapped_column(String(20), default="MANUAL")  # MANUAL/EXAMPLE/AI/IMPORT
    allocation: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # 설비 배정안
    note: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = now_col()
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    plans: Mapped[list["ProductionPlan"]] = relationship(
        back_populates="schedule", order_by="ProductionPlan.id")


class ProductionPlan(Base):
    __tablename__ = "production_plan"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_no: Mapped[str] = mapped_column(String(40), unique=True)
    schedule_id: Mapped[int | None] = mapped_column(ForeignKey("production_schedule.id"),
                                                    index=True)
    due_date: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[int] = mapped_column(default=3)
    sales_order_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_order_line.id"), index=True
    )
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    planned_qty: Mapped[int]
    produced_qty: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.PlanStatus
    work_order_no: Mapped[str | None] = mapped_column(String(40), index=True)
    # 설비 배정으로 나뉜 경우 작업지시 여러 건(첫 번째 = work_order_no)
    work_order_nos: Mapped[list[str] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = now_col()

    schedule: Mapped[ProductionSchedule | None] = relationship(back_populates="plans")


class Supplier(Base):
    __tablename__ = "supplier"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))


class PurchaseOrder(Base):
    """구매 발주(원자재 · 포장재 보충). 입고하면 재고가 늘어납니다(inventory_txn RECEIPT)."""

    __tablename__ = "purchase_order"

    id: Mapped[int] = mapped_column(primary_key=True)
    po_no: Mapped[str] = mapped_column(String(40), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("supplier.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    qty: Mapped[int]
    received_qty: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.PurchaseStatus
    due_date: Mapped[date | None] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(20), default="MANUAL")  # MANUAL / MRP
    created_at: Mapped[datetime] = now_col()
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Shipment(Base):
    __tablename__ = "shipment"

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_no: Mapped[str] = mapped_column(String(40), unique=True)
    sales_order_id: Mapped[int] = mapped_column(ForeignKey("sales_order.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.ShipmentStatus
    created_at: Mapped[datetime] = now_col()
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    lines: Mapped[list["ShipmentLine"]] = relationship(
        back_populates="shipment", cascade="all, delete-orphan", order_by="ShipmentLine.id"
    )


class ShipmentLine(Base):
    __tablename__ = "shipment_line"

    id: Mapped[int] = mapped_column(primary_key=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipment.id"), index=True)
    sales_order_line_id: Mapped[int] = mapped_column(
        ForeignKey("sales_order_line.id"), index=True
    )
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    qty: Mapped[int]
    lot_no: Mapped[str | None] = mapped_column(String(60), index=True)  # MES 적재함 LOT

    shipment: Mapped[Shipment] = relationship(back_populates="lines")


class ProductionOrder(Base):
    """ERP 생산오더: 생산계획(라인) 하나를 실제 생산 지시 단위로 만든 문서.

    릴리스 때 BOM 자재 가용성(ATP)을 확인 · 예약하고 MES 로 내려보냅니다(ISA-95 L4 → L3).
    MES 실적 확인(confirmation)마다 자재 출고(GI) · 완제품 입고(GR)가 이 오더 기준으로 기록됩니다.
    """

    __tablename__ = "production_order"

    id: Mapped[int] = mapped_column(primary_key=True)
    pro_no: Mapped[str] = mapped_column(String(40), unique=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("production_plan.id"), index=True)
    schedule_id: Mapped[int | None] = mapped_column(ForeignKey("production_schedule.id"),
                                                    index=True)
    sales_order_line_id: Mapped[int | None] = mapped_column(ForeignKey("sales_order_line.id"),
                                                            index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("item.id"), index=True)
    qty: Mapped[int]  # 목표(박스)
    confirmed_qty: Mapped[int] = mapped_column(default=0)  # 실적 확인 · 양품 입고(박스)
    scrap_qty: Mapped[int] = mapped_column(default=0)  # 불합격 · 폐기(박스)
    status: Mapped[str] = mapped_column(String(20), index=True)  # enums.ProductionOrderStatus
    due_date: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[int] = mapped_column(default=3)
    routing_code: Mapped[str | None] = mapped_column(String(40))
    # BOM 스냅샷 + 예약 · 출고: [{item_code, qty_per, required, issued}]
    components: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    atp: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # 마지막 가용성 확인 결과
    work_order_nos: Mapped[list[str] | None] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = now_col()
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    teco_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProductionConfirmation(Base):
    """MES → ERP 실적 확인(적재함 LOT 단위). lot_no 기준 멱등. 자재 이동(GI · GR)을 함께 기록."""

    __tablename__ = "production_confirmation"

    id: Mapped[int] = mapped_column(primary_key=True)
    conf_no: Mapped[str] = mapped_column(String(40), unique=True)
    pro_id: Mapped[int] = mapped_column(ForeignKey("production_order.id"), index=True)
    wo_no: Mapped[str] = mapped_column(String(40), index=True)
    lot_no: Mapped[str] = mapped_column(String(60), unique=True)
    yield_qty: Mapped[int]
    scrap_qty: Mapped[int] = mapped_column(default=0)
    # [{item_code, movement: GI|GR|SCRAP, qty}]
    movements: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    inspection: Mapped[str | None] = mapped_column(String(20))  # ACCEPT / REJECT
    final: Mapped[bool] = mapped_column(default=False)  # 작업지시 완료 보고
    created_at: Mapped[datetime] = now_col()


class MasterImport(Base):
    """기준정보 · 수요 파일 가져오기 이력(ERP · MES)."""

    __tablename__ = "master_import"

    id: Mapped[int] = mapped_column(primary_key=True)
    domain: Mapped[str] = mapped_column(String(10), index=True)  # ERP / MES
    file_name: Mapped[str] = mapped_column(String(200))
    format: Mapped[str] = mapped_column(String(60))
    summary: Mapped[dict[str, Any]] = mapped_column(JSON)
    imported_by: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = now_col()
