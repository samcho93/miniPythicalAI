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


# --- 생산오더(ERP L4) ↔ MES(L3) -------------------------------------------------------
class ComponentReq(BaseModel):
    """생산오더 BOM 스냅샷 한 줄: 완제품 1단위당 소요량."""

    item_code: str
    qty_per: float = Field(gt=0)


class OrderSplit(BaseModel):
    """설비 배정안(ERP 거친 계획)에 따른 작업 단위. MES 가 작업지시로 만듭니다(key 기준 멱등)."""

    key: str  # 작업지시 멱등 키(PP-000001 또는 나눈 경우 PP-000001-2)
    qty: int = Field(gt=0)
    cell_no: int | None = Field(default=None, ge=1, le=4)
    seq: int = 0
    planned_start: datetime | None = None
    planned_end: datetime | None = None


class ProductionOrderDownload(BaseModel):
    """ERP → MES: 릴리스된 생산오더 내려보내기. pro_no 와 split.key 기준 멱등."""

    pro_no: str
    item_code: str
    qty: int = Field(gt=0)
    priority: int = Field(default=3, ge=1, le=5)
    due_date: str | None = None
    components: list[ComponentReq] = Field(default_factory=list)
    splits: list[OrderSplit] = Field(default_factory=list)  # 비면 한 건(미배정)


class GoodsMovement(BaseModel):
    item_code: str
    movement: str = Field(pattern="^(GI|GR|SCRAP)$")  # GI 자재 출고 · GR 완제품 입고 · SCRAP 폐기
    qty: float = Field(gt=0)


class ProductionConfirmationIn(BaseModel):
    """MES → ERP: 적재함 LOT 단위 실적 확인(양품 · 불량 · 자재 이동 · 검사 판정). lot_no 기준 멱등."""

    pro_no: str
    wo_no: str
    lot_no: str
    yield_qty: int = Field(ge=0)  # 합격 박스(입고)
    scrap_qty: int = Field(default=0, ge=0)  # 불합격 박스
    movements: list[GoodsMovement] = Field(default_factory=list)
    inspection: str | None = None  # ACCEPT / REJECT
    final: bool = False  # 이 작업지시 완료
