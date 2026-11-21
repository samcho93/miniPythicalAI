"""라인 실시간 스냅샷 (게이트웨이 → 버스 → line-api → WebSocket → 3D 트윈).

토픽 `factory/{line_id}/line/snapshot`, REST `GET /api/line/state`, WS `/api/line/ws` 가
모두 이 스키마를 사용합니다. 길이 단위는 미터, 각도는 라디안(theta 는 도)입니다.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

LineState = Literal["IDLE", "READY", "RUNNING", "PAUSED", "ERROR"]
PdmLevel = Literal["NORMAL", "WARNING", "CRITICAL"]

LINE_STATE_CODES: dict[int, LineState] = {
    0: "IDLE", 1: "READY", 2: "RUNNING", 3: "PAUSED", 9: "ERROR",
}
ERROR_TEXT: dict[int, str] = {
    0: "",
    1: "비상정지",
    2: "안전펜스·도어 열림",
    3: "에어압 저하",
    4: "UR 보호정지",
    5: "UR 응답 시간 초과",
}


class Counters(BaseModel):
    infeed: int = 0  # 투입(공급 감지)
    good: int = 0  # 양품(박스 배치 완료)
    defect: int = 0  # 불량·미픽 통과
    box_count: int = 0  # 박스 내 수량 0~BOX_CAPACITY
    crate_count: int = 0  # 적재함 박스 수
    crate_target: int = 5
    crates_shipped: int = 0


class Interlocks(BaseModel):
    estop_ok: bool = True
    door_ok: bool = True
    air_ok: bool = True
    ur_protective_stop: bool = False


class Lamps(BaseModel):
    green: bool = False
    yellow: bool = False
    red: bool = False
    buzzer: bool = False


class LineStatus(BaseModel):
    state: LineState = "IDLE"
    error_code: int = 0
    error_text: str = ""
    auto_mode: bool = True
    counters: Counters = Field(default_factory=Counters)
    interlocks: Interlocks = Field(default_factory=Interlocks)
    lamps: Lamps = Field(default_factory=Lamps)


class ConveyorState(BaseModel):
    running: bool = False
    speed_mps: float = 0.0
    encoder: int = 0  # 누적 카운트


class Workpiece(BaseModel):
    """비전이 검출해 엔코더로 추적 중인 공작물 (벨트 위)."""

    id: int
    x: float
    y: float
    theta_deg: float
    state: Literal["TRACKED", "TARGETED"] = "TRACKED"
    color: str | None = None  # 제품 색(factory_common.cells.COLORS 키), None = 흰색


class DeltaState(BaseModel):
    state: Literal["IDLE", "TO_PICK", "GRIP", "TO_PLACE", "RELEASE", "RETURN", "FAULT"] = "IDLE"
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0
    vacuum_on: bool = False
    holding_id: int | None = None
    holding_theta_deg: float = 0.0


class BoxState(BaseModel):
    """컨베이어 옆 박스 흐름: 대기(infeed) → 적재(station) → UR 픽 위치(ur_pick)."""

    station_state: Literal["ABSENT", "ARRIVING", "FILLING", "FULL", "LEAVING"] = "ABSENT"
    station_x: float = 0.0  # 적재 박스의 현재 X (이동 중 보간용)
    station_count: int = 0
    ur_pick_present: bool = False  # UR 픽 위치에 만재 박스가 있음


class UrState(BaseModel):
    joints: list[float] = Field(default_factory=lambda: [0.0] * 6)  # rad, base→wrist3
    program_state: Literal["STOPPED", "PLAYING", "PAUSED"] = "STOPPED"
    program_name: str = ""
    safety: Literal["NORMAL", "PROTECTIVE_STOP", "EMERGENCY_STOP", "UNKNOWN"] = "NORMAL"
    busy: bool = False
    holding_box: bool = False
    # 2지 그리퍼(열린 트레이 파지). 실장비는 그리퍼 I/O 확정 전까지 UNKNOWN(화면은 holding_box 로 대신 표시)
    gripper: Literal["OPEN", "CLOSING", "CLOSED", "OPENING", "UNKNOWN"] = "UNKNOWN"
    joint_currents: list[float] = Field(default_factory=lambda: [0.0] * 6)
    joint_temps: list[float] = Field(default_factory=lambda: [0.0] * 6)


class CrateState(BaseModel):
    state: Literal["EMPTY", "LOADING", "FULL", "SHIPPING"] = "EMPTY"
    count: int = 0
    capacity: int = 5
    x: float = 0.0  # 출고 이동 중 현재 X
    present: bool = True


class SensorValue(BaseModel):
    equipment_code: str
    metric: str
    value: float
    unit: str
    status: PdmLevel = "NORMAL"


class PdmAlertBrief(BaseModel):
    id: int
    equipment_code: str
    level: PdmLevel
    message: str


class PdmState(BaseModel):
    level: PdmLevel = "NORMAL"
    equipment_levels: dict[str, PdmLevel] = Field(default_factory=dict)
    alerts: list[PdmAlertBrief] = Field(default_factory=list)


class ProductInfo(BaseModel):
    """설비가 지금 생산 중인 완제품(색상)."""

    item_code: str
    color: str  # WHT / RED / YEL / GRN / BLU
    color_name: str
    hex: str


class LineSnapshot(BaseModel):
    ts: datetime
    seq: int = 0
    line_id: str = "line1"
    cell_no: int = 1  # 설비 번호(1~4)
    product: ProductInfo | None = None
    work_order_no: str | None = None
    hw_mode: Literal["sim", "real"] = "sim"
    line: LineStatus = Field(default_factory=LineStatus)
    conveyor: ConveyorState = Field(default_factory=ConveyorState)
    workpieces: list[Workpiece] = Field(default_factory=list)
    delta: DeltaState = Field(default_factory=DeltaState)
    box: BoxState = Field(default_factory=BoxState)
    ur: UrState = Field(default_factory=UrState)
    crate: CrateState = Field(default_factory=CrateState)
    sensors: list[SensorValue] = Field(default_factory=list)
    pdm: PdmState = Field(default_factory=PdmState)


class CellBrief(BaseModel):
    """설비(셀) 구성 정보: 활성 여부 · 생산 제품 · 배치 위치."""

    cell_no: int
    line_id: str
    active: bool
    state: LineState = "IDLE"
    product: ProductInfo | None = None
    work_order_no: str | None = None


class FactorySnapshot(BaseModel):
    """공장 전체(활성 설비 전부) 스냅샷 — WS `/api/line/ws` 가 보냅니다."""

    ts: datetime
    cell_count: int
    max_cells: int
    cells: list[LineSnapshot] = Field(default_factory=list)
