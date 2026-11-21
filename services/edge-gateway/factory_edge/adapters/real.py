"""실제 장비 어댑터 (HW_MODE=real). 모두 **실장비 미검증**입니다.

- UR3: Dashboard Server(TCP 29999)로 상위 명령, 상태는 RTDE(30004, `ur_rtde` 패키지 선택 설치).
  조깅·이동 명령(movej/movel/speedj 등)은 의도적으로 제공하지 않습니다(불변 원칙 3).
- 델타: 제어기 미정(12장 2번) → 스텁. 호출 시 NotImplementedError.
- 카메라: OpenCV VideoCapture(USB). GigE 등은 카메라 확정(12장 4번) 후 교체.
- 센서: DAQ 미정(12장 5번) → PLC 요약값(D300~)만 사용하고 파형은 없음.
"""

import socket
from typing import Any

import numpy as np
from numpy.typing import NDArray

from factory_common.cells import eq_code
from factory_edge.adapters.base import DeltaStatus, Frame, Image, SensorSample, UrStatus

ALLOWED_DASHBOARD = {"load", "play", "pause", "stop", "programstate", "robotmode",
                     "safetystatus", "get loaded program"}


class UrDashboardClient:  # pragma: no cover - 실장비 필요
    def __init__(self, host: str, port: int = 29999, timeout: float = 3.0) -> None:
        self.host, self.port, self.timeout = host, port, timeout

    def send(self, command: str) -> str:
        verb = command.strip().lower()
        if not any(verb == a or verb.startswith(a + " ") for a in ALLOWED_DASHBOARD):
            raise PermissionError(f"허용되지 않은 UR 명령입니다: {command}")
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as s:
            s.recv(1024)  # 접속 인사말
            s.sendall((command.strip() + "\n").encode())
            return s.recv(1024).decode(errors="replace").strip()


class RealUrAdapter:  # pragma: no cover - 실장비 필요
    def __init__(self, host: str, program_name: str) -> None:
        self.dash = UrDashboardClient(host)
        self.program_name = program_name
        self._rtde: Any = None
        try:
            import rtde_receive

            self._rtde = rtde_receive.RTDEReceiveInterface(host)
        except Exception:
            self._rtde = None  # RTDE 미설치/미연결: 관절값 없이 상태만

    def get_state(self) -> UrStatus:
        joints, currents, temps = [0.0] * 6, [0.0] * 6, [0.0] * 6
        safety = "UNKNOWN"
        if self._rtde is not None:
            joints = list(self._rtde.getActualQ())
            currents = list(self._rtde.getActualCurrent())
            temps = list(self._rtde.getJointTemperatures())
            mode = int(self._rtde.getSafetyMode())
            safety = {1: "NORMAL", 3: "PROTECTIVE_STOP", 7: "EMERGENCY_STOP"}.get(mode, "UNKNOWN")
        try:
            prog = self.dash.send("programState")
        except OSError:
            prog = "STOPPED"
        state = "PLAYING" if "PLAYING" in prog else "PAUSED" if "PAUSED" in prog else "STOPPED"
        return UrStatus(joints=joints, program_state=state, program_name=self.program_name,
                        safety=safety, busy=state == "PLAYING", holding_box=False,
                        joint_currents=currents, joint_temps=temps)

    def dashboard(self, command: str) -> str:
        return self.dash.send(command)


class StubDeltaAdapter:
    """델타 제어기 연결 방식이 확정되기 전까지의 스텁."""

    def pick(self, x: float, y: float, theta: float, t: float) -> bool:
        raise NotImplementedError("델타 제어기 인터페이스 미확정(CLAUDE.md 12장 2번)")

    def place(self, slot_index: int) -> bool:
        raise NotImplementedError("델타 제어기 인터페이스 미확정(CLAUDE.md 12장 2번)")

    def home(self) -> None:
        raise NotImplementedError("델타 제어기 인터페이스 미확정(CLAUDE.md 12장 2번)")

    def get_state(self) -> DeltaStatus:
        return DeltaStatus("FAULT", 0.0, 0.0, 0.0, False, False, 0.0, 0, 0, 0)


class OpenCvCamera:  # pragma: no cover - 실장비 필요
    def __init__(self, index: int, encoder_source: Any = None) -> None:
        import cv2

        self._cap = cv2.VideoCapture(index)
        self._encoder_source = encoder_source

    def grab(self) -> Frame | None:

        ok, img = self._cap.read()
        if not ok:
            return None
        encoder = int(self._encoder_source()) if self._encoder_source else 0
        # 컬러 그대로 전달(검출은 채널 최댓값 사용 → 색상 제품도 검출)
        return Frame(image=np.asarray(img, dtype=np.uint8), encoder=encoder)


class PlcSummarySensors:
    """DAQ 없이 PLC 요약 레지스터(D300~)만 센서값으로 씁니다."""

    # (PLC 태그, 설비 역할, 측정 항목) — 설비 코드는 셀 번호로 만듭니다(factory_common.cells)
    MAPPING = [
        ("S_CONV_VIB", "CONV", "vib_rms"), ("S_CONV_CURRENT", "CONV", "current"),
        ("S_CONV_TEMP", "CONV", "temp"), ("S_DELTA_CURRENT", "DELTA", "current"),
        ("S_DELTA_TEMP", "DELTA", "temp"), ("S_VACUUM", "DELTA", "vacuum"),
        ("S_AIR_PRESSURE", "AIR", "pressure"),
    ]

    def __init__(self, read_tags: Any, plc_map: Any, cell: int = 1) -> None:
        self._read, self._map, self._cell = read_tags, plc_map, cell

    def read(self) -> list[SensorSample]:
        tags = self._read()
        return [
            SensorSample(eq_code(role, self._cell), metric, tags[name] * self._map[name].scale,
                         self._map[name].unit)
            for name, role, metric in self.MAPPING
        ]

    def vibration_window(self) -> tuple[str, int, NDArray[np.float32]] | None:
        return None


class NoPdmCamera:
    """예지보전 카메라 미설치(실장비 모델 미정, 12장 4번)."""

    def grab(self, purpose: str) -> Image | None:
        return None
