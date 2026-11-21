"""레코더: 버스의 텔레메트리를 시계열 테이블·객체 저장소에 기록합니다(원시 데이터 장기 보존)."""

import base64
import threading
from datetime import datetime
from typing import Any

import numpy as np

from factory_ai.features import wave_to_bytes
from factory_common.bus import EventBus
from factory_common.cells import eq_code
from factory_common.db import session_factory
from factory_common.equipment import ensure_equipment
from factory_common.models import (
    ImageAsset,
    PlcTagLog,
    RobotState,
    SensorReading,
    VibrationWindow,
    VisionDetection,
    VisionPdmEvent,
)
from factory_common.objstore import ObjectStore


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


class Recorder:
    def __init__(self, bus: EventBus, store: ObjectStore, line_id: str, cell: int = 1) -> None:
        self.store, self.line_id = store, line_id
        self.cam_a, self.cam_b = eq_code("CAMA", cell), eq_code("CAMB", cell)
        self._lock = threading.Lock()
        self._rows: list[Any] = []
        self._images: list[tuple[dict[str, Any], int]] = []
        with session_factory()() as db:
            self.eq = ensure_equipment(db, line_id)
        bus.subscribe(f"factory/{line_id}/sensor/#", self._sensor)
        bus.subscribe(f"factory/{line_id}/plc/tag/+", self._tag)
        bus.subscribe(f"factory/{line_id}/robot/+/state", self._robot)
        bus.subscribe(f"factory/{line_id}/vision/pick/detection", self._detection)
        bus.subscribe(f"factory/{line_id}/vision/pdm/+", self._vision_pdm)

    def _add(self, row: Any) -> None:
        with self._lock:
            self._rows.append(row)

    def _sensor(self, _topic: str, p: dict[str, Any]) -> None:
        eq_id, cond = self.eq[p["equipment_code"]], p.get("cond", {})
        ts = _ts(p["ts"])
        if "wave_b64" in p:
            wave = np.frombuffer(base64.b64decode(p["wave_b64"]), dtype=np.float32)
            key = f"vibration/{p['equipment_code']}/{ts:%Y%m%d}/{ts:%H%M%S%f}.npy"
            self.store.put(key, wave_to_bytes(wave))
            self._add(VibrationWindow(
                ts=ts, equipment_id=eq_id, line_id=self.line_id,
                sample_rate_hz=p["sample_rate_hz"], n_samples=len(wave),
                rms=float(np.sqrt(np.mean(wave.astype(np.float64) ** 2))), object_key=key,
                cond_speed=cond.get("speed"), cond_running=cond.get("running"),
                work_order_no=cond.get("work_order_no"),
            ))
            return
        self._add(SensorReading(
            ts=ts, equipment_id=eq_id, metric=p["metric"], line_id=self.line_id,
            value=float(p["value"]), unit=p["unit"], cond_speed=cond.get("speed"),
            cond_running=cond.get("running"), work_order_no=cond.get("work_order_no"),
        ))

    def _tag(self, _topic: str, p: dict[str, Any]) -> None:
        self._add(PlcTagLog(ts=_ts(p["ts"]), tag=p["tag"], line_id=self.line_id,
                            value=float(p["value"])))

    def _robot(self, _topic: str, p: dict[str, Any]) -> None:
        self._add(RobotState(
            ts=_ts(p["ts"]), equipment_id=self.eq[p["equipment_code"]], line_id=self.line_id,
            state=p["state"], safety=p.get("safety"), joints=p.get("joints"),
            tcp=p.get("tcp"), currents=p.get("currents"), temps=p.get("temps"),
        ))

    def _detection(self, _topic: str, p: dict[str, Any]) -> None:
        self._add(VisionDetection(
            ts=_ts(p["ts"]), track_id=p["track_id"], equipment_id=self.eq[self.cam_a],
            line_id=self.line_id, x=p["x"], y=p["y"], theta_deg=p["theta_deg"],
            length=p["length"], width=p["width"], confidence=p["confidence"],
            encoder=p["encoder"], status=p["status"],
        ))

    def _vision_pdm(self, _topic: str, p: dict[str, Any]) -> None:
        with self._lock:
            self._images.append((p, self.eq[p["equipment_code"]]))

    def flush(self) -> int:
        """버퍼를 DB 에 기록하고 기록한 행 수를 돌려줍니다."""
        with self._lock:
            rows, self._rows = self._rows, []
            images, self._images = self._images, []
        if not rows and not images:
            return 0
        with session_factory()() as db:
            db.add_all(rows)
            for p, eq_id in images:
                ts = _ts(p["ts"])
                asset_id = None
                if p.get("jpeg_b64"):
                    key = f"images/{self.line_id}/{p['target']}/{ts:%Y%m%d}/{ts:%H%M%S%f}.jpg"
                    self.store.put(key, base64.b64decode(p["jpeg_b64"]))
                    asset = ImageAsset(ts=ts, equipment_id=self.eq[self.cam_b], target=p["target"],
                                       object_key=key)
                    db.add(asset)
                    db.flush()
                    asset_id = asset.id
                db.add(VisionPdmEvent(ts=ts, equipment_id=eq_id, target=p["target"],
                                      line_id=self.line_id, metrics=p["metrics"],
                                      image_asset_id=asset_id))
            db.commit()
        return len(rows) + len(images)
