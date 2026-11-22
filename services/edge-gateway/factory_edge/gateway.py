"""엣지 게이트웨이 본체.

tick(dt) 마다: (sim 이면 시뮬레이터 1스텝) → PLC 태그 읽기 → 카메라 A 검출·트래킹 → 델타 픽/플레이스
스케줄링 → LOT 흐름 추적 → 버스 발행(스냅샷·센서·이벤트) 을 수행합니다.

안전: 게이트웨이는 비상정지·인터락을 읽기만 합니다. 상위 명령은 PLC 의 CMD_* 펄스 비트로만 전달하고,
실제 기동 가능 여부는 PLC 시퀀스가 판단합니다(불변 원칙 2·4).
"""

import base64
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import cv2
import numpy as np

from factory_common.bus import EventBus, topic
from factory_common.cells import COLORS, ROLES, color_of_item, eq_code
from factory_common.lineconfig import LineConfig, PlcMap
from factory_common.twin import (
    ERROR_TEXT,
    LINE_STATE_CODES,
    BoxState,
    ConveyorState,
    Counters,
    CrateState,
    DeltaState,
    Interlocks,
    Lamps,
    LineSnapshot,
    LineStatus,
    PdmState,
    ProductInfo,
    SensorValue,
    UrState,
    Workpiece,
)
from factory_edge.adapters.base import (
    CameraAdapter,
    DeltaRobotAdapter,
    PdmCameraAdapter,
    PlcAdapter,
    SensorAdapter,
    UrAdapter,
)
from factory_vision.calibration import load_calibration
from factory_vision.pdm_vision import PURPOSES, analyze, thermal_to_color
from factory_vision.pick_detector import PickDetector, annotate
from factory_vision.tracker import ConveyorTracker

COMMANDS = {
    "start": "CMD_START", "stop": "CMD_STOP", "pause": "CMD_PAUSE",
    "resume": "CMD_RESUME", "reset": "CMD_RESET",
}
LOGGED_TAGS = (
    "LINE_STATE", "ERROR_CODE", "CNT_INFEED", "CNT_GOOD", "CNT_DEFECT", "BOX_COUNT",
    "CRATE_COUNT", "CRATES_SHIPPED", "PDM_LEVEL",
)
QUEUE_ENTRIES = 16

DeltaLit = Literal["IDLE", "TO_PICK", "GRIP", "TO_PLACE", "RELEASE", "RETURN", "FAULT"]
DELTA_STATES: dict[str, DeltaLit] = {
    "IDLE": "IDLE", "TO_PICK": "TO_PICK", "GRIP": "GRIP", "HOLDING": "TO_PLACE",
    "TO_PLACE": "TO_PLACE", "RELEASE": "RELEASE", "RETURN": "RETURN", "FAULT": "FAULT",
}
UR_PROGRAM: dict[str, Literal["STOPPED", "PLAYING", "PAUSED"]] = {
    "STOPPED": "STOPPED", "PLAYING": "PLAYING", "PAUSED": "PAUSED",
}
UR_SAFETY: dict[str, Literal["NORMAL", "PROTECTIVE_STOP", "EMERGENCY_STOP", "UNKNOWN"]] = {
    "NORMAL": "NORMAL", "PROTECTIVE_STOP": "PROTECTIVE_STOP",
    "EMERGENCY_STOP": "EMERGENCY_STOP",
}
GRIPPER_STATES: dict[str, Literal["OPEN", "CLOSING", "CLOSED", "OPENING", "UNKNOWN"]] = {
    k: k for k in ("OPEN", "CLOSING", "CLOSED", "OPENING")
}


@dataclass
class Adapters:
    plc: PlcAdapter
    delta: DeltaRobotAdapter
    ur: UrAdapter
    sensors: SensorAdapter
    camera_a: CameraAdapter
    camera_b: PdmCameraAdapter
    sim: Any = None  # FactorySim (sim 모드에서 박스·적재함 위치 표시용)


@dataclass
class LotFlow:
    """공작물 → 박스 → 적재함 → 출고 흐름 (LOT 번호 생성)."""

    run_id: str
    box_seq: int = 0
    crate_seq: int = 0
    current_box: list[int] = field(default_factory=list)
    waiting_boxes: deque[dict[str, Any]] = field(default_factory=deque)
    crate_boxes: list[dict[str, Any]] = field(default_factory=list)

    def piece_lot(self, piece_id: int) -> str:
        return f"WP-{self.run_id}-{piece_id:06d}"

    def close_box(self) -> dict[str, Any]:
        self.box_seq += 1
        box = {"lot_no": f"BX-{self.run_id}-{self.box_seq:05d}",
               "pieces": [self.piece_lot(p) for p in self.current_box]}
        self.current_box = []
        self.waiting_boxes.append(box)
        return box

    def ship_crate(self) -> dict[str, Any]:
        self.crate_seq += 1
        crate = {"lot_no": f"CR-{self.run_id}-{self.crate_seq:04d}", "boxes": self.crate_boxes}
        self.crate_boxes = []
        return crate


class Gateway:
    def __init__(
        self, cfg: LineConfig, plc_map: PlcMap, bus: EventBus, adapters: Adapters,
        hw_mode: str = "sim", clock: Callable[[], float] | None = None,
        origin: datetime | None = None,
    ) -> None:
        self.cfg, self.map, self.bus, self.hw = cfg, plc_map, bus, adapters
        self.hw_mode = hw_mode
        self.line_id = cfg.line_id
        self._clock = clock or (lambda: float(adapters.sim.t))
        self.origin = origin or datetime.now(UTC)
        self.lock = threading.RLock()
        self.seq = 0
        self.tags: dict[str, int] = adapters.plc.read_all()
        self._prev_tags = dict(self.tags)
        # LOT 번호에 설비 번호를 넣어 설비끼리 겹치지 않게: CR-<시작시각>-<설비>-0001
        self.lots = LotFlow(run_id=f"{self.origin:%y%m%d%H%M%S}-{int(cfg.get('cell', 1))}")
        self.events: deque[dict[str, Any]] = deque(maxlen=300)
        self.sensor_values: list[SensorValue] = []
        self.pdm_provider: Callable[[], PdmState] = PdmState
        self.camera_jpeg: dict[str, bytes] = {}
        self.vision_metrics: dict[str, float] = {}
        self.work_order_no: str | None = None
        self.product_item: str | None = None  # 생산 중 완제품 품목(색상)
        self.cell = int(cfg.get("cell", 1))
        # 역할 → 설비 코드(셀별). line.yaml 단독 실행 시에는 셀 1 코드
        self.codes: dict[str, str] = dict(cfg.get("equipment") or
                                          {role: eq_code(role, self.cell) for role in ROLES})
        cam = cfg["camera_a"]
        piece = cfg["workpiece"]
        self.detector = PickDetector(load_calibration(cam["calibration"]),
                                     piece["length"], piece["width"])
        self.cpm = float(cfg["conveyor"]["encoder_counts_per_m"])
        self.tracker = ConveyorTracker(self.cpm)
        self._target: int | None = None
        self._holding_piece: int | None = None
        self._last_delta_places = 0
        # 예지보전 카메라는 주기(기본 10초)가 길어, 기동 1초 뒤 첫 촬영을 해 화면이 비어 있지 않게 합니다.
        first_b = max(0.0, float(cfg["camera_b"]["period_s"]) - 1.0)
        self._timers = {"cam_a": 0.0, "cam_b": first_b, "state": 0.0, "vib": 0.0, "snap": 0.0}
        self._snapshot: LineSnapshot | None = None
        self._bpx = 4.0
        try:
            calib_b = load_calibration_b()
            self._bpx = float(calib_b.get("belt_px_per_mm", 4.0))
        except OSError:
            pass

    # --- 시각 ------------------------------------------------------------------
    @property
    def clock(self) -> float:
        return self._clock()

    def now(self) -> datetime:
        return self.origin + timedelta(seconds=self.clock)

    # --- 외부 요청 ---------------------------------------------------------------
    def command(self, name: str) -> None:
        """상위 명령을 PLC 펄스 비트로 전달합니다. 수락 여부는 PLC 시퀀스가 결정합니다."""
        if name not in COMMANDS:
            raise ValueError(f"허용되지 않은 명령: {name}")
        with self.lock:
            self.hw.plc.write(COMMANDS[name], True)
            self._event("COMMAND", self.codes["LINE"], f"상위 명령 전달: {name}")

    def set_product(self, item_code: str | None) -> None:
        """생산 품목(색상) 지정: 작업오더 시작 시 MES 연동이 호출합니다. 시뮬레이터는 공급 색을 바꿉니다."""
        color = color_of_item(item_code)
        with self.lock:
            if item_code == self.product_item:
                return
            self.product_item = item_code
            if self.hw.sim is not None:
                self.hw.sim.product_color = color
            if item_code:
                name = COLORS[color].name_ko if color else item_code
                self._event("PRODUCT", self.codes["LINE"], f"생산 품목 전환: {item_code} ({name})")

    def product(self) -> ProductInfo | None:
        color = color_of_item(self.product_item)
        if not self.product_item or color is None:
            return None
        c = COLORS[color]
        return ProductInfo(item_code=self.product_item, color=color, color_name=c.name_ko,
                           hex=c.hex)

    def set_pdm_level(self, level: int) -> None:
        """AI 권고 단계(0 정상/1 주의/2 위험)를 PLC 에 전달합니다. 정지 판단은 PLC 가 합니다."""
        with self.lock:
            if self.tags.get("PDM_LEVEL") != level:
                self.hw.plc.write("PDM_LEVEL", level)

    # --- 주기 ------------------------------------------------------------------
    def tick(self, dt: float) -> None:
        with self.lock:
            if self.hw.sim is not None:
                self.hw.sim.step(dt)
            self.tags = self.hw.plc.read_all()
            self._delta_bookkeeping()
            self._on_tag_changes()
            for key in self._timers:
                self._timers[key] += dt
            if self._timers["cam_a"] >= self.cfg["camera_a"]["period_s"]:
                self._timers["cam_a"] = 0.0
                self._camera_a()
            self._delta_logic()
            if self._timers["state"] >= self.cfg["sensors"]["state_period_s"]:
                self._timers["state"] = 0.0
                self._publish_state()
            if self._timers["vib"] >= self.cfg["sensors"]["vibration"]["period_s"]:
                self._timers["vib"] = 0.0
                self._publish_vibration()
            if self._timers["cam_b"] >= self.cfg["camera_b"]["period_s"]:
                self._timers["cam_b"] = 0.0
                self._camera_b()
            self.seq += 1
            self._snapshot = None
            if self._timers["snap"] >= 0.1:
                self._timers["snap"] = 0.0
                self.bus.publish(topic(self.line_id, "line", "snapshot"),
                                 {"seq": self.seq, "ts": self.now().isoformat()})
            self._prev_tags = self.tags

    # --- 카메라 A: 검출 → 트래킹 → 픽 큐 ------------------------------------------
    def _camera_a(self) -> None:
        frame = self.hw.camera_a.grab()
        if frame is None:
            return
        dets = self.detector.detect(frame.image)
        confirmed, matched = self.tracker.update(dets, frame.encoder)
        ts = self.now()
        for tr in confirmed:
            self.bus.publish(topic(self.line_id, "vision", "pick", "detection"), {
                "ts": ts.isoformat(), "track_id": tr.id, "x": tr.x_at(frame.encoder, self.cpm),
                "y": tr.y, "theta_deg": tr.theta_deg, "length": tr.length, "width": tr.width,
                "confidence": tr.confidence, "encoder": frame.encoder,
                "status": "ACCEPTED" if tr.ok else "REJECTED",
            })
        x_end = float(self.cfg["conveyor"]["x_end"])
        self.tracker.prune(self.tags["ENCODER"], x_end)
        labeled: list[tuple[Any, int | None]] = list(matched)
        ok, jpg = cv2.imencode(".jpg", annotate(frame.image, labeled),
                               [cv2.IMWRITE_JPEG_QUALITY, 75])
        if ok:
            self.camera_jpeg["a"] = jpg.tobytes()
        self._write_pick_queue()

    def _write_pick_queue(self) -> None:
        enc = self.tags["ENCODER"]
        entries = [t for t in self.tracker.tracks if t.confirmed][:QUEUE_ENTRIES]
        block: list[int] = []
        for t in entries:
            first = t.encoder_first & 0xFFFFFFFF
            block += [round(t.x_at(enc, self.cpm) * 10000), round(t.y * 10000),
                      round(t.theta_deg * 10), 1 if t.ok else 0, first & 0xFFFF, first >> 16]
        block += [0] * (QUEUE_ENTRIES * 6 - len(block))
        self.hw.plc.write("PICK_QUEUE_LEN", len(entries))
        self.hw.plc.write_block("PICK_QUEUE", [_s16(v) for v in block])

    # --- 델타 스케줄링 ------------------------------------------------------------
    def _delta_bookkeeping(self) -> None:
        """배치 완료된 공작물을 현재 박스 목록에 넣습니다(박스 만재 판정보다 먼저)."""
        d = self.hw.delta.get_state()
        if d.places_done > self._last_delta_places:
            self._last_delta_places = d.places_done
            if self._holding_piece is not None:
                self.lots.current_box.append(self._holding_piece)
                self._holding_piece = None

    def _delta_logic(self) -> None:
        d = self.hw.delta.get_state()
        tags = self.tags
        if d.state == "HOLDING" and self._target is not None:
            self._holding_piece = self._target
            self.tracker.remove(self._target)
            self._target = None
        elif d.state in ("IDLE", "RETURN") and self._target is not None and not d.holding:
            self._target = None  # 픽 실패: 트랙은 남겨 두고 다른 공작물로

        if d.state == "IDLE" and tags["DELTA_PERMIT"]:
            dcfg = self.cfg["delta"]
            lead = float(dcfg["timing"]["move_to_pick_s"])
            v = tags["CONV_SPEED"] * self.map["CONV_SPEED"].scale
            lo, hi = dcfg["pick_window_x"]
            enc = tags["ENCODER"]
            for tr in sorted(self.tracker.tracks, key=lambda t: -t.x_at(enc, self.cpm)):
                if not (tr.confirmed and tr.ok):
                    continue
                x_pred = tr.x_at(enc, self.cpm) + v * lead
                if lo <= x_pred <= hi:
                    if self.hw.delta.pick(x_pred, tr.y, tr.theta_deg, self.clock + lead):
                        self._target = tr.id
                    break
        elif d.state == "HOLDING":
            ready = tags["BOX_STEP"] == 1 and tags["BOX_AT_STATION"]
            if ready and tags["BOX_COUNT"] < tags["BOX_CAPACITY"]:
                self.hw.delta.place(tags["BOX_COUNT"])

    # --- 태그 변화 → 이벤트·LOT 흐름 ------------------------------------------------
    def _on_tag_changes(self) -> None:
        cur, prev = self.tags, self._prev_tags
        ts = self.now().isoformat()
        for name in LOGGED_TAGS:
            if cur[name] != prev.get(name):
                self.bus.publish(topic(self.line_id, "plc", "tag", name),
                                 {"ts": ts, "tag": name, "value": cur[name]})
        if cur["LINE_STATE"] != prev.get("LINE_STATE") or cur["ERROR_CODE"] != prev.get(
            "ERROR_CODE"
        ):
            state = LINE_STATE_CODES.get(cur["LINE_STATE"], "IDLE")
            err = ERROR_TEXT.get(cur["ERROR_CODE"], f"에러 {cur['ERROR_CODE']}")
            self._event("STATE", self.codes["LINE"], f"설비 상태: {state}" + (f" ({err})" if err else ""),
                        state=state, error_code=cur["ERROR_CODE"], error_text=err)
        if cur["BOX_STEP"] == 2 and prev.get("BOX_STEP") == 1:
            box = self.lots.close_box()
            self._event("BOX_FULL", self.codes["DELTA"], f"박스 만재: {box['lot_no']}", box=box)
        if cur["CRATE_COUNT"] > prev.get("CRATE_COUNT", 0) and self.lots.waiting_boxes:
            box = self.lots.waiting_boxes.popleft()
            self.lots.crate_boxes.append(box)
            self._event("BOX_LOADED", self.codes["UR3"],
                        f"UR 적재 완료: {box['lot_no']} ({cur['CRATE_COUNT']}/"
                        f"{cur['CRATE_TARGET']})", box=box)
        if cur["CRATES_SHIPPED"] > prev.get("CRATES_SHIPPED", 0):
            crate = self.lots.ship_crate()
            self._event("CRATE_SHIPPED", self.codes["LINE"],
                        f"적재함 출고: {crate['lot_no']} (박스 {len(crate['boxes'])}개)",
                        crate=crate, defect_total=cur["CNT_DEFECT"])

    def _event(self, etype: str, equipment: str, message: str, **data: Any) -> None:
        ev = {"ts": self.now().isoformat(), "type": etype, "equipment_code": equipment,
              "message": message, **data}
        self.events.appendleft({k: ev[k] for k in ("ts", "type", "equipment_code", "message")})
        self.bus.publish(topic(self.line_id, "line", "event"), ev)

    def add_event(self, etype: str, equipment: str, message: str) -> None:
        with self.lock:
            self._event(etype, equipment, message)

    # --- 센서·로봇 상태 발행 --------------------------------------------------------
    def _cond(self) -> dict[str, Any]:
        speed = self.tags["CONV_SPEED"] * self.map["CONV_SPEED"].scale
        return {"speed": speed, "running": self.tags["LINE_STATE"] == 2,
                "work_order_no": self.work_order_no}

    def _publish_state(self) -> None:
        ts, cond = self.now().isoformat(), self._cond()
        values: list[SensorValue] = []
        samples = list(self.hw.sensors.read())
        ur = self.hw.ur.get_state()
        for s in samples:
            values.append(SensorValue(equipment_code=s.equipment_code, metric=s.metric,
                                      value=s.value, unit=s.unit))
        values.append(SensorValue(equipment_code=self.codes["UR3"], metric="current_max",
                                  value=round(max(ur.joint_currents), 3), unit="A"))
        values.append(SensorValue(equipment_code=self.codes["UR3"], metric="temp_max",
                                  value=round(max(ur.joint_temps), 2), unit="°C"))
        for sv in values:
            self.bus.publish(topic(self.line_id, "sensor", sv.equipment_code, sv.metric), {
                "ts": ts, "equipment_code": sv.equipment_code, "metric": sv.metric,
                "value": sv.value, "unit": sv.unit, "cond": cond,
            })
        for key in self.pdm_purposes():
            pp = PURPOSES[key]
            if pp.metric in self.vision_metrics:
                values.append(SensorValue(equipment_code=self.codes[pp.role], metric=pp.metric,
                                          value=round(self.vision_metrics[pp.metric], 2),
                                          unit=pp.unit))
        self.sensor_values = values
        d = self.hw.delta.get_state()
        state = LINE_STATE_CODES.get(self.tags["LINE_STATE"], "IDLE")
        self.bus.publish(topic(self.line_id, "robot", self.codes["UR3"], "state"), {
            "ts": ts, "equipment_code": self.codes["UR3"], "state": ur.program_state, "safety": ur.safety,
            "joints": ur.joints, "tcp": None, "currents": ur.joint_currents,
            "temps": ur.joint_temps,
        })
        self.bus.publish(topic(self.line_id, "robot", self.codes["DELTA"], "state"), {
            "ts": ts, "equipment_code": self.codes["DELTA"], "state": d.state, "safety": state,
            "joints": None, "tcp": [d.x, d.y, d.z], "currents": None, "temps": None,
        })

    def _publish_vibration(self) -> None:
        win = self.hw.sensors.vibration_window()
        if win is None:
            return
        eq, fs, wave = win
        self.bus.publish(topic(self.line_id, "sensor", eq, "vibration"), {
            "ts": self.now().isoformat(), "equipment_code": eq, "sample_rate_hz": fs,
            "wave_b64": base64.b64encode(wave.astype(np.float32).tobytes()).decode(),
            "cond": self._cond(),
        })

    def _camera_b(self) -> None:
        """예지보전 카메라: 설정한 용도(camera_b.purposes)마다 촬영 → 측정 → 발행 → 합성 영상."""
        ts = self.now().isoformat()
        tiles: list[np.ndarray] = []
        for key in self.pdm_purposes():
            purpose = PURPOSES[key]
            img = self.hw.camera_b.grab(key)
            if img is None:
                continue
            value = analyze(key, img, self._bpx)
            if value is not None:
                self.vision_metrics[purpose.metric] = value
            shown = thermal_to_color(img) if purpose.thermal else cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
            ok, jpg = cv2.imencode(".jpg", shown, [cv2.IMWRITE_JPEG_QUALITY, 80])
            self.bus.publish(topic(self.line_id, "vision", "pdm", key), {
                "ts": ts, "equipment_code": self.codes[purpose.role], "target": key,
                "metrics": {purpose.metric_key: value},
                "jpeg_b64": base64.b64encode(jpg.tobytes()).decode() if ok else None,
            })
            cv2.rectangle(shown, (0, 0), (shown.shape[1], 18), (0, 0, 0), -1)
            cv2.putText(shown, _ascii(key) + (f" {value:.1f}" if value is not None else ""),
                        (4, 13), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (255, 255, 255), 1, cv2.LINE_AA)
            tiles.append(shown)
        if tiles:
            h = min(t.shape[0] for t in tiles)
            tiles = [t[:h] for t in tiles]
            ok, jpg = cv2.imencode(".jpg", np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                self.camera_jpeg["b"] = jpg.tobytes()

    def pdm_purposes(self) -> list[str]:
        """설정된 예지보전 카메라 용도(알 수 없는 키는 무시)."""
        keys = self.cfg["camera_b"].get("purposes") or ["belt_tracking", "pad_inspection"]
        return [k for k in keys if k in PURPOSES]

    # --- 스냅샷 ------------------------------------------------------------------
    def snapshot(self) -> LineSnapshot:
        with self.lock:
            if self._snapshot is None:
                self._snapshot = self._build_snapshot()
            return self._snapshot

    def _build_snapshot(self) -> LineSnapshot:
        t, cfg = self.tags, self.cfg
        state = LINE_STATE_CODES.get(t["LINE_STATE"], "IDLE")
        enc = t["ENCODER"]
        d = self.hw.delta.get_state()
        ur = self.hw.ur.get_state()
        sim = self.hw.sim
        box_cfg, crate_cfg = cfg["box"], cfg["crate"]
        # 박스·적재함 위치: sim 이면 모사값, 실장비면 PLC 스텝으로 추정
        if sim is not None:
            station_x, ur_present = float(sim.station_x), bool(sim.ur_box_present)
            crate_x, crate_present = float(sim.crate_x), bool(sim.crate_present)
        else:
            station_x, ur_present = float(box_cfg["station_pos"][0]), bool(t["BOX_AT_UR"])
            crate_x, crate_present = float(crate_cfg["pos"][0]), bool(t["CRATE_PRESENT"])
        box_step = t["BOX_STEP"]
        station_state: Literal["ABSENT", "ARRIVING", "FILLING", "FULL", "LEAVING"]
        crate_state: Literal["EMPTY", "LOADING", "FULL", "SHIPPING"]
        if box_step == 0:
            station_state = "ARRIVING" if t["BOX_CONV_RUN"] else "ABSENT"
        elif box_step == 1:
            station_state = "FILLING"
        else:
            station_state = "LEAVING" if t["BOX_CONV_RUN"] else "FULL"
        if t["SHIP_STEP"] == 1:
            crate_state = "SHIPPING"
        elif t["CRATE_COUNT"] >= t["CRATE_TARGET"]:
            crate_state = "FULL"
        else:
            crate_state = "LOADING" if t["CRATE_COUNT"] else "EMPTY"
        pieces = [
            Workpiece(id=tr.id, x=round(tr.x_at(enc, self.cpm), 4), y=round(tr.y, 4),
                      theta_deg=round(tr.theta_deg, 1),
                      state="TARGETED" if tr.id == self._target else "TRACKED")
            for tr in self.tracker.tracks if tr.confirmed
        ]
        pdm = self.pdm_provider()
        sensors = [
            sv.model_copy(update={"status": pdm.equipment_levels.get(sv.equipment_code,
                                                                       "NORMAL")})
            for sv in self.sensor_values
        ]
        delta_state = d.state if d.state != "HOLDING" else "TO_PLACE"
        product = self.product()
        if product is not None:
            pieces = [p.model_copy(update={"color": product.color}) for p in pieces]
        return LineSnapshot(
            ts=self.now(), seq=self.seq, line_id=self.line_id, cell_no=self.cell,
            product=product, work_order_no=self.work_order_no,
            hw_mode="real" if self.hw_mode == "real" else "sim",
            line=LineStatus(
                state=state, error_code=t["ERROR_CODE"],
                error_text=ERROR_TEXT.get(t["ERROR_CODE"], ""), auto_mode=bool(t["AUTO_MODE"]),
                counters=Counters(
                    infeed=t["CNT_INFEED"], good=t["CNT_GOOD"], defect=t["CNT_DEFECT"],
                    box_count=t["BOX_COUNT"], crate_count=t["CRATE_COUNT"],
                    crate_target=t["CRATE_TARGET"], crates_shipped=t["CRATES_SHIPPED"],
                ),
                interlocks=Interlocks(
                    estop_ok=bool(t["ESTOP_OK"]), door_ok=bool(t["DOOR_OK"]),
                    air_ok=bool(t["AIR_OK"]), ur_protective_stop=bool(t["UR_PROTECTIVE"]),
                ),
                lamps=Lamps(green=bool(t["LAMP_GREEN"]), yellow=bool(t["LAMP_YELLOW"]),
                            red=bool(t["LAMP_RED"]), buzzer=bool(t["BUZZER"])),
            ),
            conveyor=ConveyorState(
                running=bool(t["CONV_RUN"]),
                speed_mps=round(t["CONV_SPEED"] * self.map["CONV_SPEED"].scale, 4), encoder=enc,
            ),
            workpieces=pieces,
            delta=DeltaState(
                state=DELTA_STATES.get(delta_state, "FAULT"),
                x=round(d.x, 4), y=round(d.y, 4), z=round(d.z, 4), vacuum_on=bool(t["VACUUM_ON"]),
                holding_id=self._holding_piece if d.holding else None,
                holding_theta_deg=round(d.holding_theta_deg, 1),
            ),
            box=BoxState(station_state=station_state, station_x=round(station_x, 4),
                         station_count=t["BOX_COUNT"], ur_pick_present=ur_present),
            ur=UrState(
                joints=ur.joints,
                program_state=UR_PROGRAM.get(ur.program_state, "STOPPED"),
                program_name=ur.program_name,
                safety=UR_SAFETY.get(ur.safety, "UNKNOWN"),
                busy=ur.busy, holding_box=ur.holding_box,
                gripper=GRIPPER_STATES.get(ur.gripper, "UNKNOWN"),
                joint_currents=ur.joint_currents, joint_temps=ur.joint_temps,
            ),
            crate=CrateState(state=crate_state, count=t["CRATE_COUNT"],
                             capacity=t["CRATE_TARGET"], x=round(crate_x, 4),
                             present=crate_present),
            sensors=sensors,
            pdm=pdm,
        )


def load_calibration_b() -> dict[str, Any]:
    import yaml

    from factory_common.lineconfig import config_dir

    with (config_dir() / "calibration" / "camera_b.yaml").open(encoding="utf-8") as f:
        data: dict[str, Any] = yaml.safe_load(f)
    return data


def _ascii(text: str) -> str:
    return text.encode("ascii", "replace").decode()


def _s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v >= 0x8000 else v
