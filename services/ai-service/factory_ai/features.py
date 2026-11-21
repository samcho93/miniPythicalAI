"""특징 추출 배치: 원시 시계열(sensor_reading, vibration_window, vision_pdm_event) → feature_window.

설비별로 마지막 윈도우 다음부터 window_s 단위로 처리하므로 주기적으로 반복 호출하면 됩니다.
라벨은 fault_injection_event(고장 주입 이력)에서 윈도우 중앙 시각 기준으로 붙입니다.
"""

import io
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_common.cells import PDM_ROLES, cell_line_id, cell_of, eq_code, role_of
from factory_common.db import as_utc
from factory_common.models import (
    Equipment,
    FaultInjectionEvent,
    FeatureWindow,
    SensorReading,
    VibrationWindow,
    VisionPdmEvent,
)
from factory_common.objstore import ObjectStore

BANDS = ((0, 50), (50, 200), (200, 500), (500, 1000))
# 고장 종료 직후 잔류 영향(모터 잔열, 최근 20회 픽 실패율, 10초 주기 비전 값)이 남는 구간.
# "normal" 과 섞이지 않도록 "recovery" 로 라벨링하고 학습·평가에서 제외합니다.
RECOVERY_S = 90.0


def wave_to_bytes(wave: NDArray[np.float32]) -> bytes:
    buf = io.BytesIO()
    np.save(buf, wave.astype(np.float32), allow_pickle=False)
    return buf.getvalue()


def wave_from_bytes(data: bytes) -> NDArray[np.float32]:
    return np.asarray(np.load(io.BytesIO(data), allow_pickle=False), dtype=np.float32)


def vibration_features(wave: NDArray[np.float32], fs: int) -> dict[str, float]:
    x = wave.astype(np.float64)
    x = x - x.mean()
    rms = float(np.sqrt(np.mean(x**2))) + 1e-12
    kurt = float(np.mean(x**4) / rms**4)
    crest = float(np.max(np.abs(x)) / rms)
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1 / fs)
    out = {"vib_rms": rms, "vib_kurtosis": kurt, "vib_crest": crest}
    for lo, hi in BANDS:
        band = spec[(freqs >= lo) & (freqs < hi)].sum()
        out[f"vib_band_{lo}_{hi}"] = float(np.log10(band + 1e-9))
    return out


def _floor(ts: datetime, window_s: float) -> datetime:
    epoch = ts.timestamp()
    return datetime.fromtimestamp(epoch - epoch % window_s, tz=ts.tzinfo)


def extract_features(
    db: Session, store: ObjectStore, line_id: str, until: datetime, window_s: float
) -> int:
    """until 이전에 끝나는 새 윈도우를 모두 처리하고 생성한 윈도우 수를 돌려줍니다.

    대상: 모든 설비(셀)의 컨베이어 · 델타(factory_common.cells.PDM_ROLES). line_id 는 하위 호환용이며
    윈도우에는 설비가 속한 셀의 line_id 를 기록합니다. 원시 데이터가 없는 셀은 건너뜁니다.
    """
    eq_ids = {e.code: e.id for e in db.scalars(select(Equipment))}
    created = 0
    for code in sorted(eq_ids):
        cell = cell_of(code)
        if role_of(code) not in PDM_ROLES or cell is None:
            continue
        created += _extract_one(db, store, cell_line_id(cell), code, eq_ids, until, window_s)
    db.commit()
    return created


def _extract_one(
    db: Session, store: ObjectStore, line_id: str, code: str, eq_ids: dict[str, int],
    until: datetime, window_s: float,
) -> int:
    eq_id = eq_ids[code]
    last = db.scalar(select(func.max(FeatureWindow.ts_end)).where(
        FeatureWindow.equipment_id == eq_id))
    if last is None:
        first = db.scalar(select(func.min(SensorReading.ts)).where(
            SensorReading.equipment_id == eq_id))
        if first is None:
            return 0
        start = _floor(as_utc(first), window_s)
    else:
        start = as_utc(last)
    step = timedelta(seconds=window_s)
    if start + step > until:
        return 0
    end_all = start + step * int((until - start) / step)

    # 구간 원시 데이터를 한 번에 읽어 윈도우로 나눕니다.
    role, cell = role_of(code), cell_of(code) or 1
    air = eq_code("AIR", cell)
    related = [eq_id] + ([eq_ids[air]] if role == "DELTA" and air in eq_ids else [])
    readings = db.execute(
        select(SensorReading.ts, SensorReading.equipment_id, SensorReading.metric,
               SensorReading.value, SensorReading.cond_speed, SensorReading.cond_running,
               SensorReading.work_order_no)
        .where(SensorReading.equipment_id.in_(related), SensorReading.ts >= start,
               SensorReading.ts < end_all)
    ).all()
    vibs = db.execute(
        select(VibrationWindow.ts, VibrationWindow.object_key, VibrationWindow.sample_rate_hz,
               VibrationWindow.cond_speed)
        .where(VibrationWindow.equipment_id == eq_id, VibrationWindow.ts >= start,
               VibrationWindow.ts < end_all)
    ).all() if role == "CONV" else []
    vis_events = db.execute(
        select(VisionPdmEvent.ts, VisionPdmEvent.metrics)
        .where(VisionPdmEvent.equipment_id == eq_id, VisionPdmEvent.ts < end_all)
        .order_by(VisionPdmEvent.ts)
    ).all()
    faults = db.scalars(select(FaultInjectionEvent).where(
        FaultInjectionEvent.equipment_id == eq_id)).all()

    n_win = int((end_all - start) / step)
    buckets: dict[int, list[Any]] = defaultdict(list)
    for r in readings:
        buckets[int((as_utc(r.ts) - start) / step)].append(r)
    vib_buckets: dict[int, list[Any]] = defaultdict(list)
    for v in vibs:
        vib_buckets[int((as_utc(v.ts) - start) / step)].append(v)

    for i in range(n_win):
        ws, we = start + step * i, start + step * (i + 1)
        rows = buckets.get(i, [])
        feats, cond = _window_features(code, eq_id, rows, vib_buckets.get(i, []), store,
                                       list(vis_events), we)
        mid = ws + step / 2
        label, fault_id = "normal", None
        recovery = timedelta(seconds=RECOVERY_S)
        for f in faults:
            f_end = as_utc(f.ended_at) if f.ended_at else None
            if as_utc(f.started_at) <= mid and (f_end is None or mid < f_end):
                label, fault_id = f.fault_type, f.id
            elif label == "normal" and f_end is not None and f_end <= mid < f_end + recovery:
                label, fault_id = "recovery", f.id
        db.add(FeatureWindow(
            equipment_id=eq_id, line_id=line_id, ts_start=ws, ts_end=we, features=feats,
            cond=cond, label=label, fault_event_id=fault_id,
            n_raw=len(rows) + len(vib_buckets.get(i, [])),
        ))
    return n_win


def _window_features(
    code: str, eq_id: int, rows: list[Any], vibs: list[Any], store: ObjectStore,
    vis_events: list[Any], window_end: datetime,
) -> tuple[dict[str, float], dict[str, Any]]:
    own = [r for r in rows if r.equipment_id == eq_id]
    if not own:
        return {}, {"speed": 0.0, "running_ratio": 0.0, "work_order_no": None}
    by_metric: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        key = r.metric if r.equipment_id == eq_id else f"air_{r.metric}"
        by_metric[key].append(float(r.value))
        if role_of(code) == "CONV" and (r.cond_speed or 0) > 0:
            # 컨베이어 구동 중 값만 따로 모아 운전조건 차이(정지 구간 혼입)를 줄입니다.
            by_metric[f"{key}@run"].append(float(r.value))
    cond = {
        "speed": float(np.mean([r.cond_speed or 0.0 for r in own])),
        "running_ratio": float(np.mean([1.0 if r.cond_running else 0.0 for r in own])),
        "work_order_no": next((r.work_order_no for r in reversed(own) if r.work_order_no), None),
    }

    def mean(metric: str) -> float:
        vals = by_metric.get(metric)
        return float(np.mean(vals)) if vals else 0.0

    latest_vis: dict[str, Any] = {}
    for ts, metrics in vis_events:  # 용도(target)별 최신 측정값을 합침
        if as_utc(ts) < window_end and metrics:
            latest_vis.update({k: v for k, v in metrics.items() if v is not None})
    feats: dict[str, float]
    if role_of(code) == "CONV":
        run_current = by_metric.get("current@run") or by_metric.get("current", [0.0])
        feats = {"current_mean": float(np.mean(run_current)),
                 "current_std": float(np.std(run_current)),
                 "temp_mean": mean("temp"),
                 "belt_offset_abs": abs(float(latest_vis.get("belt_offset_mm") or 0.0))}
        # 선택 용도(camera_b.purposes)의 측정값: 켠 경우에만 특징에 포함
        for vis_key, feat in (("belt_wear_pct", "belt_wear"), ("motor_hotspot_c", "motor_hotspot")):
            if vis_key in latest_vis:
                feats[feat] = float(latest_vis[vis_key])
        running_vibs = [v for v in vibs if (v.cond_speed or 0) > 0]
        cond["conveyor_running_ratio"] = float(np.mean([(r.cond_speed or 0) > 0 for r in own]))
        if not running_vibs:
            # 컨베이어가 이 구간 내내 멈춰 있었음: 운전조건이 달라 평가하지 않습니다.
            cond["skip_reason"] = "conveyor_stopped"
            return {}, cond
        parts = [vibration_features(wave_from_bytes(store.get(v.object_key)), v.sample_rate_hz)
                 for v in running_vibs]
        for key in parts[0]:
            feats[key] = float(np.mean([p[key] for p in parts]))
    else:
        feats = {"current_mean": mean("current"), "temp_mean": mean("temp"),
                 "vacuum_mean": mean("vacuum"),
                 "pick_fail_rate": by_metric.get("pick_fail_rate", [0.0])[-1],
                 "pad_contamination": float(latest_vis.get("pad_contamination_pct") or 0.0),
                 "air_pressure_mean": mean("air_pressure")}
    return {k: round(v, 6) for k, v in feats.items()}, cond
