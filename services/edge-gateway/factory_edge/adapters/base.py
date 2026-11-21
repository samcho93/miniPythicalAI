"""하드웨어 어댑터 인터페이스. 시뮬레이터 구현(sim.py)과 실제 구현(mc.py, real.py)이 같은 모양입니다."""

from dataclasses import dataclass, field
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

Image = NDArray[np.uint8]


@dataclass
class DeltaStatus:
    state: str  # IDLE / TO_PICK / GRIP / HOLDING / TO_PLACE / RELEASE / RETURN / FAULT
    x: float
    y: float
    z: float
    vacuum_on: bool
    holding: bool
    holding_theta_deg: float
    picks_ok: int
    picks_failed: int
    places_done: int


@dataclass
class UrStatus:
    joints: list[float]
    program_state: str  # STOPPED / PLAYING / PAUSED
    program_name: str
    safety: str  # NORMAL / PROTECTIVE_STOP / EMERGENCY_STOP / UNKNOWN
    busy: bool
    holding_box: bool
    gripper: str = "UNKNOWN"  # OPEN / CLOSING / CLOSED / OPENING / UNKNOWN
    joint_currents: list[float] = field(default_factory=lambda: [0.0] * 6)
    joint_temps: list[float] = field(default_factory=lambda: [0.0] * 6)


@dataclass
class SensorSample:
    equipment_code: str
    metric: str
    value: float
    unit: str


@dataclass
class Frame:
    image: Image
    encoder: int  # 촬영 시점 엔코더 카운트


class PlcAdapter(Protocol):
    def read_all(self) -> dict[str, int]:
        """맵의 bit/word/dword 태그 전체를 읽습니다(block 제외)."""
        ...

    def write(self, tag: str, value: int | bool) -> None: ...
    def write_block(self, tag: str, values: list[int]) -> None: ...
    def close(self) -> None: ...


class DeltaRobotAdapter(Protocol):
    def pick(self, x: float, y: float, theta: float, t: float) -> bool:
        """시각 t 에 (x, y)에 있을 공작물을 집습니다(컨베이어 좌표). 수락하면 True."""
        ...

    def place(self, slot_index: int) -> bool: ...
    def home(self) -> None: ...
    def get_state(self) -> DeltaStatus: ...


class UrAdapter(Protocol):
    def get_state(self) -> UrStatus: ...
    def dashboard(self, command: str) -> str:
        """Dashboard Server 상위 명령(load/play/pause/stop). 조깅·이동 명령은 제공하지 않습니다."""
        ...


class SensorAdapter(Protocol):
    def read(self) -> list[SensorSample]: ...
    def vibration_window(self) -> tuple[str, int, NDArray[np.float32]] | None:
        """(설비 코드, 샘플링 Hz, 파형) 또는 DAQ 가 없으면 None."""
        ...


class CameraAdapter(Protocol):
    def grab(self) -> Frame | None: ...


class PdmCameraAdapter(Protocol):
    def grab(self, purpose: str) -> Image | None:
        """용도(factory_vision.pdm_vision.PURPOSES 의 키)에 맞는 그레이스케일 영상. 없으면 None."""
        ...
