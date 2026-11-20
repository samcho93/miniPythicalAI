"""OEE·생산량 집계. 라인 시각(plc_tag_log 의 ts) 기준이라 시뮬레이터 빠른 진행에도 맞습니다.

- 가동률 = RUNNING 시간 / 계획 시간(RUNNING + PAUSED + ERROR, 대기 상태 IDLE·READY 제외)
- 성능   = (양품 + 불량 공작물) × 이상적 사이클 / RUNNING 시간 (최대 1)
- 품질   = 양품 / (양품 + 불량)
"""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.db import as_utc
from factory_common.models import PlcTagLog

RUNNING, PAUSED, ERROR = 2, 3, 9


def oee(db: Session, now: datetime, hours: float, ideal_cycle_s: float) -> dict[str, Any]:
    start = now - timedelta(hours=hours)
    before = db.scalar(select(PlcTagLog.value).where(
        PlcTagLog.tag == "LINE_STATE", PlcTagLog.ts < start).order_by(PlcTagLog.ts.desc()))
    changes = db.execute(select(PlcTagLog.ts, PlcTagLog.value).where(
        PlcTagLog.tag == "LINE_STATE", PlcTagLog.ts >= start, PlcTagLog.ts <= now)
        .order_by(PlcTagLog.ts)).all()
    run_s = planned_s = 0.0
    cur_state, cur_ts = (int(before) if before is not None else 0), start
    for ts, value in [*changes, (now, None)]:
        span = (as_utc(ts) - cur_ts).total_seconds()
        if cur_state == RUNNING:
            run_s += span
        if cur_state in (RUNNING, PAUSED, ERROR):
            planned_s += span
        cur_ts = as_utc(ts)
        if value is not None:
            cur_state = int(value)
    good = _increments(db, "CNT_GOOD", start, now)
    defect = _increments(db, "CNT_DEFECT", start, now)
    availability = run_s / planned_s if planned_s > 0 else 0.0
    performance = min(1.0, (good + defect) * ideal_cycle_s / run_s) if run_s > 0 else 0.0
    quality = good / (good + defect) if good + defect > 0 else 0.0
    return {
        "availability": round(availability, 4), "performance": round(performance, 4),
        "quality": round(quality, 4), "oee": round(availability * performance * quality, 4),
        "run_seconds": round(run_s, 1), "planned_seconds": round(planned_s, 1),
        "good_pieces": good, "defect_pieces": defect, "window_hours": hours,
    }


def _increments(db: Session, tag: str, start: datetime, end: datetime) -> int:
    rows = db.scalars(select(PlcTagLog.value).where(
        PlcTagLog.tag == tag, PlcTagLog.ts >= start, PlcTagLog.ts <= end, PlcTagLog.value > 0))
    return sum(1 for _ in rows)


def hourly(db: Session, now: datetime, bucket_min: int, buckets: int = 12
           ) -> list[dict[str, Any]]:
    """구간별 양품 박스 수(UR 적재 완료 = CRATE_COUNT 증가)와 불량 공작물 수."""
    size = timedelta(minutes=bucket_min)
    epoch = now.timestamp()
    end = datetime.fromtimestamp(epoch - epoch % size.total_seconds(), tz=now.tzinfo) + size
    start = end - size * buckets
    good, defect = [0] * buckets, [0] * buckets
    rows = db.execute(select(PlcTagLog.ts, PlcTagLog.tag).where(
        PlcTagLog.tag.in_(("CRATE_COUNT", "CNT_DEFECT")), PlcTagLog.ts >= start,
        PlcTagLog.ts < end, PlcTagLog.value > 0)).all()
    for ts, tag in rows:
        i = int((as_utc(ts) - start) / size)
        if 0 <= i < buckets:
            (good if tag == "CRATE_COUNT" else defect)[i] += 1
    return [{"bucket": (start + size * i).isoformat(), "good": good[i], "defect": defect[i]}
            for i in range(buckets)]
