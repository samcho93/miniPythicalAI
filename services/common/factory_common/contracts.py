"""서비스 간(ERP ↔ MES) 메시지 계약. docs/interfaces.md 와 함께 갱신합니다."""

from datetime import datetime

from pydantic import BaseModel, Field


class WorkOrderCreate(BaseModel):
    """ERP → MES: 생산계획을 작업오더로 전송. plan_no 가 같으면 멱등(기존 작업오더 반환).

    cell_no · seq · planned_* 는 설비 배정안(factory_common.planning)에서 옵니다. 없으면 미배정 —
    MES 가 비어 있는 설비에 자동으로 배정합니다.
    """

    plan_no: str | None = None
    item_code: str
    target_qty: int = Field(gt=0, description="목표 수량 (완제품 단위: 박스)")
    cell_no: int | None = Field(default=None, ge=1, le=4)
    seq: int = 0
    priority: int = Field(default=3, ge=1, le=5)
    planned_start: datetime | None = None
    planned_end: datetime | None = None


class ProductionReceipt(BaseModel):
    """MES → ERP: 실적 확정에 따른 생산 입고. lot_no 기준 멱등."""

    item_code: str
    qty: int = Field(gt=0)
    lot_no: str
    work_order_no: str
    work_order_completed: bool = False
