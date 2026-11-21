"""OEE·생산량 집계. 라인 시각(plc_tag_log 의 ts) 기준이라 시뮬레이터 빠른 진행에도 맞습니다.

- 가동률 = RUNNING 시간 / 계획 시간(RUNNING + PAUSED + ERROR, 대기 상태 IDLE·READY 제외)
- 성능   = (양품 + 불량 공작물) × 이상적 사이클 / RUNNING 시간 (최대 1)
- 품질   = 양품 / (양품 + 불량)
설비(셀)가 여러 대면 line_id 로 설비별 계산, line_ids 를 주면 시간 · 수량을 합해 공장 전체로 계산합니다.
"""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.db import as_utc
from factory_common.models import PlcTagLog

RUNNING, PAUSED, ERROR = 2, 3, 9


def _times(db: Session, start: datetime, now: datetime, line_id: str | None
           ) -> tuple[float, float]:
    """(RUNNING 초, 계획 시간 초)."""
    where = [PlcTagLog.tag == "LINE_STATE"]
    if line_id is not None:
        where.append(PlcTagLog.line_id == line_id)
    before = db.scalar(select(PlcTagLog.value).where(*where, PlcTagLog.ts < start)
                       .order_by(PlcTagLog.ts.desc()))
    changes = db.execute(select(PlcTagLog.ts, PlcTagLog.value).where(
        *where, PlcTagLog.ts >= start, PlcTagLog.ts <= now).order_by(PlcTagLog.ts)).all()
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
    return run_s, planned_s


def oee(db: Session, now: datetime, hours: float, ideal_cycle_s: float,
        line_id: str | None = None, line_ids: list[str] | None = None) -> dict[str, Any]:
    """line_id: 설비 1대. line_ids: 여러 설비 합계(없고 line_id 도 없으면 모든 기록을 한 라인처럼)."""
    start = now - timedelta(hours=hours)
    lines: list[str | None] = list(line_ids) if line_ids else [line_id]
    run_s = planned_s = 0.0
    good = defect = 0
    for ln in lines:
        r, p = _times(db, start, now, ln)
        run_s, planned_s = run_s + r, planned_s + p
        good += _increments(db, "CNT_GOOD", start, now, ln)
        defect += _increments(db, "CNT_DEFECT", start, now, ln)
    availability = run_s / planned_s if planned_s > 0 else 0.0
    performance = min(1.0, (good + defect) * ideal_cycle_s / run_s) if run_s > 0 else 0.0
    quality = good / (good + defect) if good + defect > 0 else 0.0
    return {
        "availability": round(availability, 4), "performance": round(performance, 4),
        "quality": round(quality, 4), "oee": round(availability * performance * quality, 4),
        "run_seconds": round(run_s, 1), "planned_seconds": round(planned_s, 1),
        "good_pieces": good, "defect_pieces": defect, "window_hours": hours,
    }


def _increments(db: Session, tag: str, start: datetime, end: datetime,
                line_id: str | None = None) -> int:
    where = [PlcTagLog.tag == tag, PlcTagLog.ts >= start, PlcTagLog.ts <= end,
             PlcTagLog.value > 0]
    if line_id is not None:
        where.append(PlcTagLog.line_id == line_id)
    return sum(1 for _ in db.scalars(select(PlcTagLog.value).where(*where)))


def hourly(db: Session, now: datetime, bucket_min: int, buckets: int = 12
           ) -> list[dict[str, Any]]:
    """구간별 양품 박스 수(UR 적재 완료 = CRATE_COUNT 증가, 설비별)와 불량 공작물 수."""
    size = timedelta(minutes=bucket_min)
    epoch = now.timestamp()
    end = datetime.fromtimestamp(epoch - epoch % size.total_seconds(), tz=now.tzinfo) + size
    start = end - size * buckets
    good, defect = [0] * buckets, [0] * buckets
    by_line: list[dict[str, int]] = [{} for _ in range(buckets)]
    rows = db.execute(select(PlcTagLog.ts, PlcTagLog.tag, PlcTagLog.line_id).where(
        PlcTagLog.tag.in_(("CRATE_COUNT", "CNT_DEFECT")), PlcTagLog.ts >= start,
        PlcTagLog.ts < end, PlcTagLog.value > 0)).all()
    for ts, tag, line in rows:
        i = int((as_utc(ts) - start) / size)
        if 0 <= i < buckets:
            if tag == "CRATE_COUNT":
                good[i] += 1
                by_line[i][line] = by_line[i].get(line, 0) + 1
            else:
                defect[i] += 1
    return [{"bucket": (start + size * i).isoformat(), "good": good[i], "defect": defect[i],
             "by_line": by_line[i]} for i in range(buckets)]
