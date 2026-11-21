"""시뮬레이션 PLC: 디바이스 메모리 + 라인 시퀀스.

시퀀스 로직은 plc/st/main_sequence.st (GX Works3 용 ST) 와 같은 내용을 파이썬으로 옮긴 것입니다.
둘 중 하나를 고치면 다른 쪽과 plc/ladder_spec.md 도 함께 고쳐야 합니다.
주소는 config/plc_map.yaml 의 태그 이름으로만 접근합니다.
"""

import threading

from factory_common.lineconfig import LineConfig, PlcMap

IDLE, READY, RUNNING, PAUSED, ERROR = 0, 1, 2, 3, 9
ERR_ESTOP, ERR_DOOR, ERR_AIR, ERR_UR_PROTECTIVE, ERR_UR_TIMEOUT = 1, 2, 3, 4, 5

UR_START_TIMEOUT_S = 5.0
UR_CYCLE_TIMEOUT_S = 30.0


class SimPlc:
    def __init__(self, plc_map: PlcMap, cfg: LineConfig) -> None:
        self.map = plc_map
        self.lock = threading.RLock()
        self.bits: dict[str, list[bool]] = {
            "X": [False] * 256, "Y": [False] * 256, "M": [False] * 2048,
        }
        self.words: list[int] = [0] * 2048  # D 레지스터(부호 있는 16비트)
        self._prev: dict[str, bool] = {}
        self._ur_timer = 0.0
        self._ur_timeout = False
        self._xfer_started = False
        self._box_left = False
        self._crate_left = False
        self.set("CRATE_TARGET", cfg.crate_capacity)
        self.set("BOX_CAPACITY", cfg.box_capacity)

    # --- 태그 접근 -------------------------------------------------------------
    def get(self, name: str) -> int:
        tag = self.map[name]
        with self.lock:
            if tag.kind == "D":
                return self.words[tag.address]
            return int(self.bits[tag.kind][tag.address])

    def on(self, name: str) -> bool:
        return bool(self.get(name))

    def set(self, name: str, value: int | bool) -> None:
        tag = self.map[name]
        with self.lock:
            if tag.kind == "D":
                self.words[tag.address] = _to_int16(int(value))
            else:
                self.bits[tag.kind][tag.address] = bool(value)

    def set_dword(self, name: str, value: int) -> None:
        """32비트 값을 하위·상위 워드 순으로 기록합니다."""
        tag = self.map[name]
        value &= 0xFFFFFFFF
        with self.lock:
            self.words[tag.address] = _to_int16(value & 0xFFFF)
            self.words[tag.address + 1] = _to_int16(value >> 16)

    # --- 디바이스 단위 접근 (MC 프로토콜 서버·어댑터용) ---------------------------
    def read_device(self, kind: str, address: int, count: int) -> list[int]:
        with self.lock:
            if kind == "D":
                return list(self.words[address : address + count])
            return [int(b) for b in self.bits[kind][address : address + count]]

    def write_device(self, kind: str, address: int, values: list[int]) -> None:
        with self.lock:
            for i, v in enumerate(values):
                if kind == "D":
                    self.words[address + i] = _to_int16(v)
                else:
                    self.bits[kind][address + i] = bool(v)

    # --- 스캔 -----------------------------------------------------------------
    def _rise(self, name: str) -> bool:
        cur = self.on(name)
        prev = self._prev.get(name, False)
        self._prev[name] = cur
        return cur and not prev

    def _take(self, name: str) -> bool:
        """펄스 요청 비트를 읽고 리셋합니다(상위 명령·델타 완료 신호)."""
        if self.on(name):
            self.set(name, False)
            return True
        return False

    def scan(self, dt: float) -> None:
        with self.lock:
            self._scan(dt)

    def _scan(self, dt: float) -> None:
        on, put, get = self.on, self.set, self.get

        start = self._rise("START_PB") | self._take("CMD_START")
        stop = self._rise("STOP_PB") | self._take("CMD_STOP")
        reset = self._rise("RESET_PB") | self._take("CMD_RESET")
        pause = self._take("CMD_PAUSE")
        resume = self._take("CMD_RESUME")

        # 1) 이상 감지 (안전 자체는 하드와이어 회로가 담당하고, PLC 는 상태를 읽어 시퀀스를 멈춥니다)
        err = 0
        if not on("ESTOP_OK"):
            err = ERR_ESTOP
        elif not on("DOOR_OK"):
            err = ERR_DOOR
        elif not on("AIR_OK"):
            err = ERR_AIR
        elif on("UR_PROTECTIVE"):
            err = ERR_UR_PROTECTIVE
        elif self._ur_timeout:
            err = ERR_UR_TIMEOUT

        # 2) 라인 상태기계
        state = get("LINE_STATE")
        if err and state != ERROR:
            state = ERROR
            put("ERROR_CODE", err)
        elif state == ERROR:
            if reset:
                self._ur_timeout = False
                if err in (0, ERR_UR_TIMEOUT):
                    state = READY
                    put("ERROR_CODE", 0)
                    if get("UR_STEP") in (1, 2):  # 핸드셰이크 재시도
                        put("UR_STEP", 0)
                        put("UR_START", False)
                        put("UR_LOAD_REQ", False)
        elif state == IDLE:
            if on("AUTO_MODE"):
                state = READY
        elif state == READY:
            if not on("AUTO_MODE"):
                state = IDLE
            elif start:
                state = RUNNING
        elif state == RUNNING:
            if stop:
                state = READY
            elif pause:
                state = PAUSED
        elif state == PAUSED:
            if stop:
                state = READY
            elif start or resume:
                state = RUNNING
        put("LINE_STATE", state)
        running = state == RUNNING

        # 3) 카운터
        if self._rise("INFEED_SENSOR"):
            put("CNT_INFEED", get("CNT_INFEED") + 1)
        if self._rise("REJECT_SENSOR"):
            put("CNT_DEFECT", get("CNT_DEFECT") + 1)

        # 4) 박스 시퀀스: 0 박스 대기 → 1 적재(0~4) → 2 박스 교체(인덱스 이송)
        #    박스 컨베이어가 한 번 이송하면 만재 박스는 UR 픽 위치로, 대기 중인 빈 박스는
        #    적재 위치로 동시에 이동합니다. 공급 컨베이어는 교체 중에도 멈추지 않습니다.
        step = get("BOX_STEP")
        box_conv = False
        if step == 0:
            if on("BOX_AT_STATION"):
                put("BOX_COUNT", 0)
                step = 1
        elif step == 1:
            if self._take("DELTA_PLACE_DONE"):
                put("BOX_COUNT", get("BOX_COUNT") + 1)
                put("CNT_GOOD", get("CNT_GOOD") + 1)
            if get("BOX_COUNT") >= get("BOX_CAPACITY"):
                step = 2
        elif step == 2:
            if not self._xfer_started and not on("BOX_AT_UR"):
                self._xfer_started = True  # UR 픽 위치가 비어야 이송 시작
                self._box_left = False
            if self._xfer_started:
                if not on("BOX_AT_STATION"):
                    self._box_left = True  # 만재 박스가 적재 위치를 떠남
                if self._box_left and on("BOX_AT_STATION"):  # 새 빈 박스 도착
                    self._xfer_started = False
                    put("BOX_COUNT", 0)
                    step = 1
                else:
                    box_conv = running
        put("BOX_STEP", step)
        put("BOX_CONV_RUN", box_conv)

        # 5) UR 핸드셰이크: UR_LOAD_REQ(Y4) → UR_RUNNING → UR_DONE
        put("UR_LOAD_DONE", False)
        ur_step = get("UR_STEP")
        if ur_step == 0:
            ready = (
                on("BOX_AT_UR") and on("CRATE_PRESENT") and get("SHIP_STEP") == 0
                and get("CRATE_COUNT") < get("CRATE_TARGET") and not on("UR_DONE")
            )
            if running and ready:
                put("UR_START", True)
                put("UR_LOAD_REQ", True)
                self._ur_timer = 0.0
                ur_step = 1
        elif ur_step == 1:
            if running:
                self._ur_timer += dt
            if on("UR_RUNNING"):
                self._ur_timer = 0.0
                ur_step = 2
            elif self._ur_timer > UR_START_TIMEOUT_S:
                self._ur_timeout = True
        elif ur_step == 2:
            if running:
                self._ur_timer += dt
            if on("UR_DONE"):
                put("UR_START", False)
                put("UR_LOAD_REQ", False)
                put("UR_LOAD_DONE", True)
                put("CRATE_COUNT", get("CRATE_COUNT") + 1)
                ur_step = 3
            elif self._ur_timer > UR_CYCLE_TIMEOUT_S:
                self._ur_timeout = True
        elif ur_step == 3:
            if not on("UR_DONE"):
                ur_step = 0
        put("UR_STEP", ur_step)

        # 6) 출고: 적재함 만재 → 출고 구동 → 새 적재함 정위치
        ship = get("SHIP_STEP")
        ship_drive = False
        if ship == 0:
            full = get("CRATE_COUNT") >= get("CRATE_TARGET") or on("CRATE_FULL")
            if running and full and ur_step in (0, 3):
                put("SHIP_REQ", True)
                self._crate_left = False
                ship = 1
        if ship == 1:
            ship_drive = running
            if not on("CRATE_PRESENT"):
                self._crate_left = True
            elif self._crate_left:  # 만재 적재함이 나가고 빈 적재함이 들어옴
                ship_drive = False
                put("SHIP_REQ", False)
                put("CRATE_COUNT", 0)
                put("CRATES_SHIPPED", get("CRATES_SHIPPED") + 1)
                ship = 0
        put("SHIP_STEP", ship)
        put("SHIP_DRIVE", ship_drive)

        # 7) 출력
        # 공급 컨베이어·델타 픽은 운전 중이면 항상 동작(박스 교체 중에도 정지하지 않음).
        # 박스가 없는 동안 델타는 집은 공작물을 들고 대기하고, 배치는 게이트웨이가
        # BOX_STEP = 1 ∧ BOX_AT_STATION 일 때만 지령합니다.
        put("CONV_RUN", running)
        put("DELTA_PERMIT", running)
        put("CAM_LIGHT", running)
        put("VACUUM_ON", on("DELTA_VAC_REQ") and on("AIR_OK"))  # 이상 시에도 파지 유지
        put("VACUUM_BLOW", on("DELTA_BLOW_REQ") and on("AIR_OK"))
        pdm = get("PDM_LEVEL")  # AI 권고 단계: 표시·경보만, 정지 판단에는 쓰지 않음
        put("LAMP_GREEN", running)
        put("LAMP_YELLOW", state in (READY, PAUSED) or pdm >= 1)
        put("LAMP_RED", state == ERROR)
        put("BUZZER", state == ERROR or pdm >= 2)
        put("AUTO_RUNNING", running)
        put("PAUSED", state == PAUSED)
        put("FAULT", state == ERROR)


def _to_int16(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value >= 0x8000 else value
