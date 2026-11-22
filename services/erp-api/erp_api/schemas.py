from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from factory_common.enums import ItemType


class Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- 품목·BOM·고객 ---------------------------------------------------------
class ItemIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    item_type: ItemType
    uom: str = Field(default="EA", max_length=10)
    color: str | None = Field(default=None, max_length=10)
    unit_cost: int = Field(default=0, ge=0)
    safety_stock: int = Field(default=0, ge=0)
    lead_time_days: int = Field(default=0, ge=0)


class ItemOut(Orm):
    id: int
    code: str
    name: str
    item_type: str
    uom: str
    color: str | None = None
    unit_cost: int = 0
    safety_stock: int = 0
    lead_time_days: int = 0


class BomIn(BaseModel):
    parent_code: str
    component_code: str
    qty_per: int = Field(gt=0)


class BomOut(BaseModel):
    id: int
    parent_code: str
    component_code: str
    qty_per: int


class CustomerIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)


class CustomerOut(Orm):
    id: int
    code: str
    name: str


# --- 수주 ------------------------------------------------------------------
class OrderLineIn(BaseModel):
    item_code: str
    qty: int = Field(gt=0)
    unit_price: int | None = Field(default=None, ge=0, description="없으면 품목 단가")


class OrderIn(BaseModel):
    customer_code: str
    due_date: date | None = None
    priority: int = Field(default=3, ge=1, le=5)
    lines: list[OrderLineIn] = Field(min_length=1)


class OrderLineOut(Orm):
    id: int
    item_id: int
    qty: int
    shipped_qty: int
    unit_price: int = 0


class OrderOut(Orm):
    id: int
    order_no: str
    customer_id: int
    status: str
    due_date: date | None
    priority: int = 3
    customer_po: str | None = None
    created_at: datetime
    lines: list[OrderLineOut]


# --- 재고 ------------------------------------------------------------------
class InventoryOut(BaseModel):
    item_code: str
    item_name: str
    item_type: str
    qty_on_hand: int


class TxnOut(Orm):
    id: int
    item_id: int
    txn_type: str
    qty: int
    ref_type: str | None
    ref_no: str | None
    note: str | None
    ts: datetime


class AdjustIn(BaseModel):
    item_code: str
    qty: int = Field(description="증감 수량 (+/−, 0 불가)")
    note: str | None = Field(default=None, max_length=200)


class ReceiptOut(BaseModel):
    lot_no: str
    item_code: str
    qty: int
    qty_on_hand: int
    duplicate: bool = Field(description="이미 반영된 LOT 이면 true (재반영하지 않음)")


# --- 생산계획 ----------------------------------------------------------------
class PlanIn(BaseModel):
    """수주 라인 기준(sales_order_line_id) 또는 품목 직접 지정(item_code + planned_qty)."""

    sales_order_line_id: int | None = None
    item_code: str | None = None
    planned_qty: int | None = Field(default=None, gt=0)


class PlanOut(Orm):
    id: int
    plan_no: str
    schedule_id: int | None = None
    sales_order_line_id: int | None
    item_id: int
    planned_qty: int
    produced_qty: int
    priority: int = 3
    due_date: date | None = None
    status: str
    work_order_no: str | None
    work_order_nos: list[str] | None = None
    created_at: datetime


# --- 출고 ------------------------------------------------------------------
class ShipmentLineIn(BaseModel):
    sales_order_line_id: int
    qty: int = Field(gt=0)
    lot_no: str | None = None


class ShipmentIn(BaseModel):
    sales_order_id: int
    lines: list[ShipmentLineIn] = Field(min_length=1)


class ShipmentLineOut(Orm):
    id: int
    sales_order_line_id: int
    item_id: int
    qty: int
    lot_no: str | None


class ShipmentOut(Orm):
    id: int
    shipment_no: str
    sales_order_id: int
    status: str
    created_at: datetime
    shipped_at: datetime | None
    lines: list[ShipmentLineOut]
