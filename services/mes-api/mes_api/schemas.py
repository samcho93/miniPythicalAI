from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from factory_common.enums import EquipmentState, LotType, Severity


class Orm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- 작업오더 ----------------------------------------------------------------
class WorkOrderOut(Orm):
    id: int
    wo_no: str
    plan_no: str | None
    item_id: int
    item_code: str | None = None
    target_qty: int
    good_qty: int
    defect_qty: int
    status: str
    cell_no: int | None = None
    seq: int = 0
    priority: int = 3
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class AssignIn(BaseModel):
    """설비 배정(디스패치): cell_no=None 이면 배정 해제."""

    cell_no: int | None = Field(default=None, ge=1, le=4)
    seq: int | None = None
    planned_start: datetime | None = None
    planned_end: datetime | None = None


# --- 실적·LOT ----------------------------------------------------------------
class ChildLotIn(BaseModel):
    lot_no: str = Field(min_length=1, max_length=60)
    lot_type: LotType = LotType.BOX
    qty: int = Field(gt=0)


class ResultIn(BaseModel):
    """실적 1건 = 출고 단위(적재함) 1개. 수량 단위는 완제품(박스)입니다."""

    work_order_no: str
    good_qty: int = Field(ge=0)
    defect_qty: int = Field(default=0, ge=0)
    defect_code: str | None = Field(default=None, max_length=40)
    lot_no: str | None = Field(default=None, max_length=60, description="미지정 시 자동 채번")
    child_lots: list[ChildLotIn] = Field(default_factory=list, description="적재함에 담긴 박스 LOT")
    scrap_pieces: int = Field(default=0, ge=0, description="이 적재함 동안 픽 실패로 폐기된 공작물(개)")
    started_at: datetime | None = None
    ended_at: datetime | None = None

    @model_validator(mode="after")
    def _some_qty(self) -> Self:
        if self.good_qty + self.defect_qty <= 0:
            raise ValueError("양품 또는 불량 수량이 1 이상이어야 합니다.")
        return self


class ResultOut(BaseModel):
    id: int
    work_order_no: str
    work_order_status: str
    lot_no: str
    good_qty: int
    defect_qty: int
    erp_synced: bool
    created_at: datetime
    inspection: str | None = None  # 검사 판정(ACCEPT / REJECT)
    insp_no: str | None = None


class LotIn(BaseModel):
    lot_no: str = Field(min_length=1, max_length=60)
    lot_type: LotType
    qty: int = Field(gt=0)
    item_code: str | None = None
    work_order_no: str | None = None
    parent_lot_no: str | None = Field(default=None, description="담는 쪽 LOT (박스/적재함)")


class LotOut(Orm):
    id: int
    lot_no: str
    lot_type: str
    item_id: int | None
    work_order_id: int | None
    qty: int
    created_at: datetime


class LotNode(BaseModel):
    lot_no: str
    lot_type: str
    qty: int
    children: list["LotNode"] = Field(default_factory=list)


class LotTrace(BaseModel):
    """LOT 추적: ancestors(담고 있는 상위 LOT, 가까운 순) + 하위 구성 트리."""

    ancestors: list[LotNode]
    lot: LotNode


# --- 품질 --------------------------------------------------------------------
class QualityIn(BaseModel):
    defect_code: str = Field(min_length=1, max_length=40)
    qty: int = Field(default=1, gt=0)
    work_order_no: str | None = None
    lot_no: str | None = None
    detail: dict[str, Any] | None = None


class QualityOut(Orm):
    id: int
    work_order_id: int | None
    lot_id: int | None
    defect_code: str
    qty: int
    detail: dict[str, Any] | None
    ts: datetime


# --- 설비·알람·정비 ------------------------------------------------------------
class EquipmentIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    equipment_type: str = Field(min_length=1, max_length=40)
    line_id: str = "line1"


class EquipmentOut(Orm):
    id: int
    code: str
    name: str
    equipment_type: str
    line_id: str
    state: str


class EquipmentStateIn(BaseModel):
    state: EquipmentState
    reason: str | None = Field(default=None, max_length=200)


class AlarmIn(BaseModel):
    equipment_code: str
    code: str = Field(min_length=1, max_length=40)
    severity: Severity
    message: str = Field(min_length=1, max_length=200)


class AlarmOut(Orm):
    id: int
    equipment_id: int
    code: str
    severity: str
    message: str
    raised_at: datetime
    cleared_at: datetime | None


class MaintenanceIn(BaseModel):
    equipment_code: str
    description: str = Field(min_length=1, max_length=400)
    source: str = Field(default="MANUAL", max_length=40)


class MaintenanceOut(Orm):
    id: int
    mo_no: str
    equipment_id: int
    status: str
    source: str
    description: str
    created_at: datetime
    closed_at: datetime | None
