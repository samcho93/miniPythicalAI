"""공장 시뮬레이터 본체: 벨트·공작물·델타·박스·UR3·적재함의 물리 모사 + SimPlc 스캔.

step(dt) 한 번이 PLC 1스캔입니다. 실제 시간과 무관하게 호출할 수 있어(빠른 데이터 생성)
시각이 필요한 쪽은 sim.t(초)를 기준으로 삼습니다.
"""

import math
from collections import deque
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from factory_common.lineconfig import LineConfig, PlcMap
from factory_sim.kinematics import UrKinematics
from factory_sim.plc import SimPlc
from factory_sim.signals import FAULT_TYPES, Fault, SensorModel

Vec = NDArray[np.float64]


@dataclass
class Piece:
    id: int
    x: float
    y: float
    theta: float  # deg, 긴 변과 +X 의 각 (−90 ~ 90)


class Motion:
    """구간(시간, 목표, 태그) 목록을 부드럽게 따라가는 보간기. 델타(XYZ)·UR(관절) 공용."""

    def __init__(self, start: Vec) -> None:
        self.pos: Vec = np.array(start, dtype=float)
        self._queue: deque[tuple[float, Vec, str, bool]] = deque()
        self._from: Vec = self.pos.copy()
        self._elapsed = -1.0

    @property
    def busy(self) -> bool:
        return bool(self._queue)

    def push(
        self, duration: float, target: Vec | list[float], tag: str = "", ease: bool = True
    ) -> None:
        """ease=False 는 선형 보간(직선 경로를 잘게 나눈 구간을 끊김 없이 잇는 데 사용)."""
        self._queue.append((max(duration, 1e-3), np.array(target, dtype=float), tag, ease))

    def clear(self) -> None:
        self._queue.clear()
        self._elapsed = -1.0

    def step(self, dt: float) -> list[str]:
        done: list[str] = []
        while dt > 1e-12 and self._queue:
            duration, target, tag, ease = self._queue[0]
            if self._elapsed < 0:
                self._from, self._elapsed = self.pos.copy(), 0.0
            use = min(dt, duration - self._elapsed)
            self._elapsed += use
            dt -= use
            a = self._elapsed / duration
            self.pos = self._from + (target - self._from) * (a * a * (3 - 2 * a) if ease else a)
            if self._elapsed >= duration - 1e-9:
                self.pos = target.copy()
                self._queue.popleft()
                self._elapsed = -1.0
                done.append(tag)
        return done


class SimDelta:
    def __init__(self, sim: "FactorySim") -> None:
        self.sim = sim
        self.cfg = sim.cfg["delta"]
        self.motion = Motion(np.array(self.cfg["home"]))
        self.state = "IDLE"
        self.holding: Piece | None = None
        self.holding_theta = 0.0
        self.picks_ok = 0
        self.picks_failed = 0
        self.places_done = 0
        self._dwell = 0.0
        piece_h = sim.cfg["workpiece"]["height"]
        self._z_pick = sim.cfg["conveyor"]["belt_z"] + piece_h
        self._z_place = sim.cfg["box"]["stand_z"] + 0.004 + piece_h
        self._z_travel = self._z_pick + 0.08

    # --- 명령 (DeltaRobotAdapter 가 호출) ---------------------------------------
    def pick(self, x: float, y: float, theta: float, t: float) -> bool:
        if self.state != "IDLE":
            return False
        duration = max(t - self.sim.t, 0.05)
        self.motion.push(duration * 0.7, [x, y, self._z_pick + 0.05])
        self.motion.push(duration * 0.3, [x, y, self._z_pick], "at_pick")
        self.holding_theta = theta
        self.state = "TO_PICK"
        return True

    def place(self, slot: int) -> bool:
        if self.state != "HOLDING":
            return False
        box = self.sim.cfg["box"]
        dx, dy = box["slots"][slot % len(box["slots"])]
        x, y = box["station_pos"][0] + dx, box["station_pos"][1] + dy
        duration = self.cfg["timing"]["move_to_place_s"]
        self.motion.push(duration * 0.6, [x, y, self._z_travel])
        self.motion.push(duration * 0.4, [x, y, self._z_place], "at_place")
        self.holding_theta = float(box["slot_theta_deg"])
        self.state = "TO_PLACE"
        return True

    def home(self) -> None:
        if self.state in ("IDLE", "RETURN"):
            return
        self.motion.clear()
        self._return()

    def _return(self) -> None:
        self.motion.push(self.cfg["timing"]["return_s"], self.cfg["home"], "home")
        self.state = "RETURN"

    # --- 주기 -----------------------------------------------------------------
    def step(self, dt: float) -> None:
        plc = self.sim.plc
        if self.state == "GRIP":
            self.motion.pos[0] += self.sim.belt_v * dt  # 파지 중 벨트 추종
            self._dwell -= dt
            if self._dwell <= 0:
                self._finish_grip()
        elif self.state == "RELEASE":
            self._dwell -= dt
            if self._dwell <= 0:
                self._finish_release()
        else:
            for tag in self.motion.step(dt):
                if tag == "at_pick":
                    plc.set("DELTA_VAC_REQ", True)
                    self.state, self._dwell = "GRIP", self.cfg["timing"]["grip_s"]
                elif tag == "at_place":
                    plc.set("DELTA_VAC_REQ", False)
                    plc.set("DELTA_BLOW_REQ", True)
                    self.state, self._dwell = "RELEASE", self.cfg["timing"]["release_s"]
                elif tag == "home":
                    self.state = "IDLE"

    def _finish_grip(self) -> None:
        sim = self.sim
        x, y = self.motion.pos[0], self.motion.pos[1]
        near = min(sim.pieces, key=lambda p: math.hypot(p.x - x, p.y - y), default=None)
        within = near is not None and (
            math.hypot(near.x - x, near.y - y) <= self.cfg["pick_tolerance_m"]
        )
        fail_p = sim.sensors.pick_fail_probability(sim.severities())
        ok = within and sim.plc.on("VACUUM_ON") and sim.rng.random() >= fail_p
        sim.sensors.record_pick(bool(ok))
        if ok and near is not None:
            sim.pieces.remove(near)
            self.holding = near
            self.picks_ok += 1
            self.state = "HOLDING"
            # 이동 높이로 들어 올려 대기(박스 교체 중이면 여기서 배치 지령을 기다림)
            self.motion.push(0.08, [x, y, self._z_travel])
        else:
            sim.plc.set("DELTA_VAC_REQ", False)
            self.picks_failed += 1
            self._return()

    def _finish_release(self) -> None:
        plc = self.sim.plc
        plc.set("DELTA_BLOW_REQ", False)
        plc.set("DELTA_PLACE_DONE", True)
        self.sim.station_count += 1
        self.holding = None
        self.places_done += 1
        self._return()


def ur_clear_z(cfg: LineConfig) -> float:
    """들고 가는 박스 바닥이 적재함 테두리(+여유 3 cm)를 넘는 툴 끝 높이."""
    box_h = float(cfg["box"]["size"][2])
    crate = cfg["crate"]
    return float(crate["floor_z"]) + float(crate["size"][2]) + box_h + 0.03


# UR 직선 경로 캐시(설정이 같으면 FactorySim 을 여러 번 만들어도 IK 를 다시 풀지 않음)
_UR_PATH_CACHE: dict[str, list[Vec]] = {}
UR_PATH_STEP_M = 0.012  # 직선 경로를 나누는 간격


def _smooth(a: float) -> float:
    return a * a * (3 - 2 * a)


class SimUr:
    """UR3: PLC 의 UR_START 를 받아 만재 박스를 적재함에 싣고 UR_DONE 을 올립니다.

    충돌 회피: 관절 공간 보간은 툴 끝이 곡선을 그려 박스가 적재함 벽 · 쌓인 박스를 스치므로,
    모든 이동을 직교 좌표 직선(수직 진입/이탈 + 적재함 테두리 위 수평 이송)으로 나눠 IK 로 풉니다.
    UR 손목(툴 축에서 0.11 m 옆)이 적재함 안으로 들어가지 않도록 그리퍼는 연장대 포함 tool_length 를 씁니다.
    """

    def __init__(self, sim: "FactorySim") -> None:
        self.sim = sim
        cfg, box, crate = sim.cfg["ur"], sim.cfg["box"], sim.cfg["crate"]
        self.cycle = cfg["cycle"]
        self.kin = UrKinematics(cfg)
        box_h = box["size"][2]
        px, py = box["ur_pick_pos"]
        cx, cy = crate["pos"]
        self.p_pick = np.array([px, py, box["stand_z"] + box_h])
        self.clear_z = ur_clear_z(sim.cfg)
        self.p_above_pick = np.array([px, py, self.clear_z])
        self.p_above_place = np.array([cx, cy, self.clear_z])
        self.p_home = np.array([(px + cx) / 2, (py + cy) / 2 - 0.05, self.clear_z + 0.03])
        self.p_place = [
            np.array([cx, cy, crate["floor_z"] + (n + 1) * box_h])
            for n in range(sim.cfg.crate_capacity)
        ]
        self._key = repr((cfg["base"], cfg.get("base_yaw_deg"), cfg["dh"], cfg.get("tool_length"),
                          box, crate, sim.cfg.crate_capacity))
        self.q_home = self._solve(self.p_home, None)
        self.motion = Motion(self.q_home)
        self.busy = False
        self.done = False
        self.holding_box = False
        # 2지 평행 그리퍼(열린 트레이를 양쪽 벽에서 집음): OPEN → CLOSING → CLOSED → OPENING → OPEN
        self.gripper = "OPEN"
        self.program_state = "PLAYING"
        self.velocity: Vec = np.zeros(6)

    def _solve(self, pos: Vec, seed: Vec | None) -> Vec:
        q = self.kin.ik(np.asarray(pos, dtype=float), seed=seed)
        if seed is not None:  # 직전 자세에서 가까운 해(2π 감김 방지)
            q = seed + (q - seed + math.pi) % (2 * math.pi) - math.pi
        return np.asarray(q)

    def line_path(self, p0: Vec, p1: Vec, seed: Vec) -> list[Vec]:
        """p0 → p1 직선을 일정 간격으로 나눈 관절각 목록(첫 점 제외). 시간 진행은 부드럽게(smoothstep)."""
        key = f"{self._key}|{p0.round(5).tolist()}|{p1.round(5).tolist()}"
        hit = _UR_PATH_CACHE.get(key)
        if hit is not None:
            return hit
        n = max(2, math.ceil(float(np.linalg.norm(p1 - p0)) / UR_PATH_STEP_M))
        out: list[Vec] = []
        q = seed
        for k in range(1, n + 1):
            q = self._solve(p0 + (p1 - p0) * _smooth(k / n), q)
            out.append(q)
        _UR_PATH_CACHE[key] = out
        return out

    def _move(self, duration: float, p0: Vec, p1: Vec, seed: Vec, tag: str = "") -> Vec:
        path = self.line_path(p0, p1, seed)
        for i, q in enumerate(path):
            self.motion.push(duration / len(path), q, tag if i == len(path) - 1 else "", ease=False)
        return path[-1]

    def frozen(self) -> bool:
        io = self.sim.io
        return (
            io["ur_protective"] or not io["estop"] or not io["door"]
            or self.program_state != "PLAYING"
        )

    def step(self, dt: float) -> None:
        sim = self.sim
        start = sim.plc.on("UR_START")
        self.velocity = np.zeros(6)
        if self.frozen():
            return
        if not self.busy:
            if self.done and not start:
                self.done = False
            elif start and not self.done and sim.ur_box_present:
                self._begin(min(sim.crate_count, len(self.p_place) - 1))
            return
        before = self.motion.pos.copy()
        for tag in self.motion.step(dt):
            if tag == "grip_start":
                self.gripper = "CLOSING"
            elif tag == "gripped":
                self.holding_box, sim.ur_box_present = True, False
                self.gripper = "CLOSED"
            elif tag == "release_start":
                self.gripper = "OPENING"
            elif tag == "released":
                self.holding_box = False
                self.gripper = "OPEN"
                sim.crate_count += 1
            elif tag == "home":
                self.busy, self.done = False, True
        self.velocity = (self.motion.pos - before) / dt

    def _begin(self, level: int) -> None:
        c, m = self.cycle, self.motion
        place = self.p_place[level]
        q = self._move(c["approach_s"] * 0.6, self.p_home, self.p_above_pick, self.q_home)
        q = self._move(c["approach_s"] * 0.4, self.p_above_pick, self.p_pick, q, "grip_start")
        m.push(c["grip_s"], q, "gripped")
        q = self._move(0.4, self.p_pick, self.p_above_pick, q)
        q = self._move(c["transfer_s"], self.p_above_pick, self.p_above_place, q)
        q = self._move(0.5, self.p_above_place, place, q, "release_start")
        m.push(c["release_s"], q, "released")
        q = self._move(0.4, place, self.p_above_place, q)
        self._move(c["return_s"], self.p_above_place, self.p_home, q, "home")
        self.busy = True

    def joint_currents(self) -> list[float]:
        gain = np.array([1.2, 2.0, 1.5, 0.6, 0.5, 0.3])
        noise = self.sim.rng.normal(0, 0.02, 6)
        return [round(float(v), 3) for v in 0.15 + gain * np.abs(self.velocity) + noise]


class FactorySim:
    def __init__(self, cfg: LineConfig, plc_map: PlcMap, seed: int = 0) -> None:
        self.cfg = cfg
        self.rng = np.random.default_rng(seed)
        self.t = 0.0
        self.plc = SimPlc(plc_map, cfg)
        # 가상 하드웨어 스위치(true = 정상). 실제 장비의 비상정지·도어·에어·UR 보호정지에 해당
        self.io: dict[str, bool] = {
            "estop": True, "door": True, "air": True, "ur_protective": False,
        }
        conv, box, crate = cfg["conveyor"], cfg["box"], cfg["crate"]
        self.pieces: list[Piece] = []
        self.product_color: str | None = None  # 생산 중 제품 색(factory_common.cells.COLORS 키), None = 흰색
        self._next_id = 1
        self.belt_v = 0.0
        self.belt_travel = 0.0
        self._next_feed = 0.02
        self.station_present = True
        self.station_count = 0
        self.station_x = float(box["station_pos"][0])
        self._xfer: float | None = None
        self.ur_box_present = False
        self.crate_count = 0
        self.crate_x = float(crate["pos"][0])
        self.crate_present = True
        self._ship = 0.0
        vib = cfg["sensors"]["vibration"]
        self.sensors = SensorModel(self.rng, int(vib["sample_rate_hz"]), float(vib["window_s"]))
        self.faults: list[Fault] = []
        self._fault_seq = 0
        self.delta = SimDelta(self)
        self.ur = SimUr(self)
        self._cpm = float(conv["encoder_counts_per_m"])
        self.plc.set("AUTO_MODE", True)
        self._write_inputs(False, False)

    # --- 고장 주입 -------------------------------------------------------------
    def severities(self) -> dict[str, float]:
        sev = dict.fromkeys(FAULT_TYPES, 0.0)
        for f in self.faults:
            if f.active(self.t):
                sev[f.fault_type] = max(sev[f.fault_type], f.level(self.t))
        return sev

    def inject_fault(
        self, fault_type: str, severity: float, duration_s: float | None,
        ramp_s: float = 0.0, start_severity: float = 0.0,
    ) -> Fault:
        """고장 주입. ramp_s > 0 이면 start_severity 에서 severity 까지 서서히 열화합니다."""
        if fault_type not in FAULT_TYPES:
            raise ValueError(f"알 수 없는 고장 유형: {fault_type}")
        self._fault_seq += 1
        end = None if duration_s is None else self.t + duration_s
        fault = Fault(self._fault_seq, fault_type, min(max(severity, 0.0), 1.0), self.t, end,
                      max(ramp_s, 0.0), min(max(start_severity, 0.0), 1.0))
        self.faults.append(fault)
        return fault

    def clear_fault(self, fault_id: int) -> bool:
        for f in self.faults:
            if f.id == fault_id and f.active(self.t):
                f.end_t = self.t
                return True
        return False

    @property
    def encoder(self) -> int:
        return int(self.belt_travel * self._cpm)

    # --- 1스텝 -----------------------------------------------------------------
    def step(self, dt: float) -> None:
        self.t += dt
        plc, cfg = self.plc, self.cfg
        conv, box, crate, wp = cfg["conveyor"], cfg["box"], cfg["crate"], cfg["workpiece"]

        # 1) 구동부: 직전 스캔의 출력(Y)에 따라 움직입니다.
        self.belt_v = float(conv["speed_mps"]) if plc.on("CONV_RUN") else 0.0
        travel = self.belt_v * dt
        self.belt_travel += travel
        for p in self.pieces:
            p.x += travel
        infeed = reject = False
        if travel > 0 and self.belt_travel >= self._next_feed:
            self.pieces.append(Piece(
                self._next_id, float(conv["x_start"]),
                float(conv["y_center"] + self.rng.uniform(-wp["y_spread"], wp["y_spread"])),
                float(self.rng.uniform(-90, 90)),
            ))
            self._next_id += 1
            jitter = self.rng.uniform(-wp["feed_jitter"], wp["feed_jitter"])
            self._next_feed += wp["feed_pitch_m"] * (1 + jitter)
            infeed = True
        if any(p.x >= conv["x_end"] for p in self.pieces):
            self.pieces = [p for p in self.pieces if p.x < conv["x_end"]]
            reject = True

        if plc.on("BOX_CONV_RUN"):
            # 인덱스 이송 1회: 만재 박스(적재 위치 → UR 픽 위치)와 빈 박스(대기 → 적재 위치)가
            # 함께 이동합니다. station_x 는 만재 박스 위치, 빈 박스는 박스 간격만큼 뒤에 있습니다.
            self._xfer = (self._xfer or 0.0) + dt / box["move_time_s"]
            sx, ux = box["station_pos"][0], box["ur_pick_pos"][0]
            self.station_present = False
            self.station_x = sx + (ux - sx) * min(1.0, self._xfer)
            if self._xfer >= 1.0:
                self.ur_box_present, self.station_count = True, 0
                self._xfer, self.station_x, self.station_present = None, float(sx), True

        if plc.on("SHIP_DRIVE"):  # 만재 적재함 출고 → 빈 적재함 정위치
            self._ship += dt / crate["ship_time_s"]
            x0, x1 = crate["pos"][0], crate["ship_to"][0]
            self.crate_x = x0 + (x1 - x0) * min(1.0, self._ship)
            self.crate_present = self._ship < 0.05
            if self._ship >= 1.0:
                self._ship, self.crate_count = 0.0, 0
                self.crate_x, self.crate_present = float(x0), True

        self.delta.step(dt)
        self.ur.step(dt)
        self.sensors.air_ok = self.io["air"]
        self.sensors.step(
            dt, self.t, self.belt_v > 0, self.delta.motion.busy, plc.on("VACUUM_ON"),
            self.severities(),
        )

        # 2) 입력(X)·아날로그 요약값 갱신 → 3) PLC 스캔
        self._write_inputs(infeed, reject)
        plc.scan(dt)

    def _write_inputs(self, infeed: bool, reject: bool) -> None:
        plc, s = self.plc, self.sensors
        air_min = self.cfg["sensors"]["air_pressure_min_mpa"]
        plc.set("ESTOP_OK", self.io["estop"])
        plc.set("DOOR_OK", self.io["door"])
        plc.set("AIR_OK", s.air_pressure >= air_min)
        plc.set("UR_PROTECTIVE", self.io["ur_protective"])
        plc.set("INFEED_SENSOR", infeed)
        plc.set("REJECT_SENSOR", reject)
        plc.set("BOX_AT_STATION", self.station_present and self._xfer is None)
        plc.set("BOX_AT_UR", self.ur_box_present)
        plc.set("CRATE_PRESENT", self.crate_present)
        plc.set("CRATE_FULL", self.crate_present and self.crate_count >= self.cfg.crate_capacity)
        plc.set("UR_RUNNING", self.ur.busy)
        plc.set("UR_DONE", self.ur.done)
        plc.set_dword("ENCODER", self.encoder)
        plc.set("CONV_SPEED", round(self.belt_v * 1000))
        plc.set("S_CONV_VIB", round(s.vib_rms * 1000))
        plc.set("S_CONV_CURRENT", round(s.conv_current * 100))
        plc.set("S_CONV_TEMP", round(s.conv_temp * 10))
        plc.set("S_DELTA_CURRENT", round(s.delta_current * 100))
        plc.set("S_DELTA_TEMP", round(s.delta_temp * 10))
        plc.set("S_VACUUM", round(s.vacuum * 10))
        plc.set("S_AIR_PRESSURE", round(s.air_pressure * 1000))
