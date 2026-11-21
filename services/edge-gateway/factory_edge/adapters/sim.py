"""시뮬레이터 어댑터: FactorySim 을 실제 장비와 같은 인터페이스로 감쌉니다."""

import numpy as np
from numpy.typing import NDArray

from factory_common.cells import COLORS, eq_code
from factory_common.lineconfig import PlcMap
from factory_edge.adapters.base import DeltaStatus, Frame, Image, SensorSample, UrStatus
from factory_sim.camera import (
    render_belt,
    render_belt_wear,
    render_camera_a,
    render_motor_thermal,
    render_pad,
)
from factory_sim.plc import SimPlc
from factory_sim.world import FactorySim


def read_all_tags(plc_map: PlcMap, plc: SimPlc) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, tag in plc_map.tags.items():
        if tag.type == "dword":
            lo, hi = plc.read_device("D", tag.address, 2)
            out[name] = (lo & 0xFFFF) | ((hi & 0xFFFF) << 16)
        elif tag.type != "block":
            out[name] = plc.get(name)
    return out


class SimPlcAdapter:
    def __init__(self, sim: FactorySim, plc_map: PlcMap) -> None:
        self.plc, self.map = sim.plc, plc_map

    def read_all(self) -> dict[str, int]:
        return read_all_tags(self.map, self.plc)

    def write(self, tag: str, value: int | bool) -> None:
        self.plc.set(tag, value)

    def write_block(self, tag: str, values: list[int]) -> None:
        t = self.map[tag]
        self.plc.write_device(t.kind, t.address, values[: t.length])

    def close(self) -> None:
        pass


class SimDeltaAdapter:
    def __init__(self, sim: FactorySim) -> None:
        self.sim = sim

    def pick(self, x: float, y: float, theta: float, t: float) -> bool:
        return self.sim.delta.pick(x, y, theta, t)

    def place(self, slot_index: int) -> bool:
        return self.sim.delta.place(slot_index)

    def home(self) -> None:
        self.sim.delta.home()

    def get_state(self) -> DeltaStatus:
        d = self.sim.delta
        x, y, z = (float(v) for v in d.motion.pos)
        return DeltaStatus(
            state=d.state, x=x, y=y, z=z, vacuum_on=self.sim.plc.on("VACUUM_ON"),
            holding=d.holding is not None, holding_theta_deg=d.holding_theta,
            picks_ok=d.picks_ok, picks_failed=d.picks_failed, places_done=d.places_done,
        )


class SimUrAdapter:
    def __init__(self, sim: FactorySim) -> None:
        self.sim = sim

    def get_state(self) -> UrStatus:
        ur, io = self.sim.ur, self.sim.io
        if not io["estop"]:
            safety = "EMERGENCY_STOP"
        elif io["ur_protective"] or not io["door"]:
            safety = "PROTECTIVE_STOP"
        else:
            safety = "NORMAL"
        temps = [round(30.0 + 2.5 * c, 1) for c in ur.joint_currents()]
        return UrStatus(
            joints=[round(float(q), 5) for q in ur.motion.pos],
            program_state=ur.program_state,
            program_name=str(self.sim.cfg["ur"]["program_name"]),
            safety=safety, busy=ur.busy, holding_box=ur.holding_box, gripper=ur.gripper,
            joint_currents=ur.joint_currents(), joint_temps=temps,
        )

    def dashboard(self, command: str) -> str:
        ur = self.sim.ur
        verb = command.strip().split()[0].lower() if command.strip() else ""
        if verb == "play":
            ur.program_state = "PLAYING"
        elif verb == "pause":
            ur.program_state = "PAUSED"
        elif verb == "stop":
            ur.program_state = "STOPPED"
        elif verb != "load":
            return f"unknown command: {command}"
        return f"ok: {verb}"


def _code(sim: FactorySim, role: str) -> str:
    """셀 설정(cells.cell_config)의 설비 코드. line.yaml 단독이면 셀 1."""
    codes = sim.cfg.get("equipment") or {}
    return str(codes.get(role) or eq_code(role, int(sim.cfg.get("cell", 1))))


class SimSensorAdapter:
    def __init__(self, sim: FactorySim) -> None:
        self.sim = sim

    def read(self) -> list[SensorSample]:
        s = self.sim.sensors
        conv, delta, air = (_code(self.sim, r) for r in ("CONV", "DELTA", "AIR"))
        return [
            SensorSample(conv, "vib_rms", round(s.vib_rms, 4), "g"),
            SensorSample(conv, "current", round(s.conv_current, 3), "A"),
            SensorSample(conv, "temp", round(s.conv_temp, 2), "°C"),
            SensorSample(delta, "current", round(s.delta_current, 3), "A"),
            SensorSample(delta, "temp", round(s.delta_temp, 2), "°C"),
            SensorSample(delta, "vacuum", round(s.vacuum_hold, 2), "kPa"),
            SensorSample(delta, "pick_fail_rate", round(s.pick_fail_rate, 1), "%"),
            SensorSample(air, "pressure", round(s.air_pressure, 4), "MPa"),
        ]

    def vibration_window(self) -> tuple[str, int, NDArray[np.float32]]:
        sim = self.sim
        wave = sim.sensors.vibration_window(sim.belt_v > 0, sim.severities())
        return _code(sim, "CONV"), sim.sensors.fs, wave


class SimCameraA:
    def __init__(self, sim: FactorySim) -> None:
        self.sim = sim

    def grab(self) -> Frame:
        sim = self.sim
        pieces = [(p.x, p.y, p.theta) for p in sim.pieces]
        image = render_camera_a(
            sim.cfg["camera_a"], sim.cfg["workpiece"], pieces, sim.plc.on("CAM_LIGHT"), sim.rng,
            belt_travel_m=sim.belt_travel,
            color_bgr=COLORS[sim.product_color].bgr if sim.product_color in COLORS else None,
        )
        return Frame(image=image, encoder=sim.encoder)


class SimCameraB:
    def __init__(self, sim: FactorySim) -> None:
        self.sim = sim
        w, h = sim.cfg["camera_b"]["image_size"]
        self.size = (int(w), int(h))

    def grab(self, purpose: str) -> Image | None:
        s, rng = self.sim.sensors, self.sim.rng
        if purpose == "belt_tracking":
            return render_belt(self.size, s.belt_offset_mm, rng)
        if purpose == "pad_inspection":
            return render_pad(self.size, s.pad_contamination, rng)
        if purpose == "belt_wear":
            return render_belt_wear(self.size, s.belt_wear_pct, rng)
        if purpose == "motor_thermal":
            return render_motor_thermal(self.size, s.conv_temp, s.motor_hotspot_c, rng)
        return None
