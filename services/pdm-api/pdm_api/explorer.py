"""예지보전 DB 탐색 · 대시보드 · AI 학습용 내보내기 (읽기 전용).

- /api/pdm/overview: 날짜별 × 설비별 요약(윈도우 수 · 이상 점수 평균/최대 · 알람 · 고장 라벨 · 정비)
- /api/pdm/db/tables: 테이블별 행 수 · 기간(원시 → 특징 → 데이터셋 → 모델 → 추론 → 알람 경로)
- /api/pdm/db/{table}: 설비 · 기간으로 거른 행 보기(최대 500)
- /api/pdm/export/features.csv: 특징 윈도우 + 라벨(학습용 표) CSV
- /api/pdm/analysis: 'AI 로 분석하기'(설비 · 기간 진단, 기록 · 메모)
라벨은 고장 주입 이력에서 오며 AI 진단 프롬프트에는 넣지 않습니다(정답 유출 방지).
"""

import csv
import io
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_ai.analysis import analyze
from factory_common.api import ActorDep, DbDep, write_audit
from factory_common.cells import PDM_ROLES, cell_of, equipment_label, role_of
from factory_common.db import as_utc
from factory_common.models import (
    DatasetVersion,
    Equipment,
    FaultInjectionEvent,
    FeatureWindow,
    InferenceResult,
    MaintenanceOrder,
    ModelRegistry,
    PdmAlert,
    PdmAnalysis,
    SensorReading,
    VibrationWindow,
    VisionPdmEvent,
)

router = APIRouter(prefix="/api/pdm", tags=["pdm-db"])

# 테이블: (모델, 시각 컬럼, 설비 컬럼, 설명, 단계)
TABLES: dict[str, tuple[Any, Any, Any, str, str]] = {
    "sensor_reading": (SensorReading, SensorReading.ts, SensorReading.equipment_id,
                       "센서 상태값(1~10Hz) + 운전조건", "원시"),
    "vibration_window": (VibrationWindow, VibrationWindow.ts, VibrationWindow.equipment_id,
                         "진동 파형(1초 윈도우, 객체 저장 키)", "원시"),
    "vision_pdm_event": (VisionPdmEvent, VisionPdmEvent.ts, VisionPdmEvent.equipment_id,
                         "예지보전 카메라 측정 · 이미지", "원시"),
    "feature_window": (FeatureWindow, FeatureWindow.ts_end, FeatureWindow.equipment_id,
                       "윈도우별 특징 + 라벨(학습 입력)", "특징"),
    "fault_injection_event": (FaultInjectionEvent, FaultInjectionEvent.started_at,
                              FaultInjectionEvent.equipment_id, "고장 · 열화 이력(라벨의 출처)",
                              "라벨"),
    "dataset_version": (DatasetVersion, DatasetVersion.created_at, None,
                        "학습 데이터 스냅샷 정의", "데이터셋"),
    "model_registry": (ModelRegistry, ModelRegistry.created_at, ModelRegistry.equipment_id,
                       "모델 · 버전 · 지표 · 상태", "모델"),
    "inference_result": (InferenceResult, InferenceResult.ts, InferenceResult.equipment_id,
                         "윈도우별 이상 점수 · 고장 확률", "추론"),
    "pdm_alert": (PdmAlert, PdmAlert.created_at, PdmAlert.equipment_id,
                  "예지보전 알람(근거 특징)", "알람"),
    "maintenance_order": (MaintenanceOrder, MaintenanceOrder.created_at,
                          MaintenanceOrder.equipment_id, "정비 오더(알람 → 조치)", "조치"),
    "pdm_analysis": (PdmAnalysis, PdmAnalysis.created_at, None, "AI 분석 기록", "분석"),
}


def _codes(db: Session) -> dict[int, str]:
    return {e.id: e.code for e in db.scalars(select(Equipment))}


def _range(frm: date | None, to: date | None, days: int,
           now: datetime | None = None) -> tuple[datetime, datetime]:
    end = datetime.combine(to, time.max, tzinfo=UTC) if to else (now or datetime.now(UTC))
    start = datetime.combine(frm, time.min, tzinfo=UTC) if frm else end - timedelta(days=days)
    return start, end


@router.get("/overview")
def overview(request: Request, db: DbDep, days: int = 7,
             cell: int | None = None) -> dict[str, Any]:
    """날짜별 · 설비별 예지보전 요약(대시보드). 기준 시각은 런타임(시뮬레이션) 시각."""
    rt = getattr(request.app.state, "runtime", None)
    start, end = _range(None, None, min(max(days, 1), 90), rt.now() if rt is not None else None)
    codes = _codes(db)
    targets = {i: c for i, c in codes.items() if role_of(c) in PDM_ROLES
               and (cell is None or cell_of(c) == cell)}
    rows: dict[tuple[str, str], dict[str, Any]] = {}

    def row(day: str, code: str) -> dict[str, Any]:
        return rows.setdefault((day, code), {
            "date": day, "equipment_code": code, "label": equipment_label(code),
            "cell_no": cell_of(code), "windows": 0, "score_sum": 0.0, "score_max": 0.0,
            "scored": 0, "over": 0, "alerts": 0, "faults": 0, "maintenance": 0,
            "labels": {}})

    for ts, eq, label in db.execute(select(FeatureWindow.ts_end, FeatureWindow.equipment_id,
                                           FeatureWindow.label)
                                    .where(FeatureWindow.ts_end >= start,
                                           FeatureWindow.ts_end <= end)):
        if eq in targets:
            r = row(as_utc(ts).date().isoformat(), targets[eq])
            r["windows"] += 1
            r["labels"][label] = r["labels"].get(label, 0) + 1
    for ts, eq, score in db.execute(select(InferenceResult.ts, InferenceResult.equipment_id,
                                           InferenceResult.anomaly_score)
                                    .where(InferenceResult.ts >= start, InferenceResult.ts <= end)):
        if eq in targets:
            r = row(as_utc(ts).date().isoformat(), targets[eq])
            r["scored"] += 1
            r["score_sum"] += score
            r["score_max"] = max(r["score_max"], score)
            r["over"] += 1 if score >= 1.0 else 0
    for model, col, key in ((PdmAlert, PdmAlert.created_at, "alerts"),
                            (FaultInjectionEvent, FaultInjectionEvent.started_at, "faults"),
                            (MaintenanceOrder, MaintenanceOrder.created_at, "maintenance")):
        for ts, eq in db.execute(select(col, model.equipment_id).where(col >= start, col <= end)):
            if eq in targets:
                row(as_utc(ts).date().isoformat(), targets[eq])[key] += 1
    out = sorted(rows.values(), key=lambda r: (r["date"], r["equipment_code"]))
    for r in out:
        r["score_mean"] = round(r.pop("score_sum") / r["scored"], 3) if r["scored"] else None
        r["score_max"] = round(r["score_max"], 3)
    # 설비별 최근 점수 추이(시간순 최대 200점)
    trend: dict[str, list[dict[str, Any]]] = {}
    for eq_id, code in targets.items():
        pts = db.execute(select(InferenceResult.ts, InferenceResult.anomaly_score)
                         .where(InferenceResult.equipment_id == eq_id,
                                InferenceResult.ts >= start)
                         .order_by(InferenceResult.ts.desc()).limit(200)).all()
        trend[code] = [{"ts": as_utc(t).isoformat(), "score": round(s, 3)} for t, s in pts[::-1]]
    return {"from": start.isoformat(), "to": end.isoformat(), "days": out,
            "equipment": sorted(targets.values()), "trend": trend}


@router.get("/db/tables")
def tables(db: DbDep) -> list[dict[str, Any]]:
    out = []
    for name, (model, ts_col, _eq, desc, stage) in TABLES.items():
        n, lo, hi = db.execute(select(func.count(), func.min(ts_col), func.max(ts_col))
                               .select_from(model)).one()
        out.append({"table": name, "stage": stage, "description": desc, "rows": int(n or 0),
                    "from": as_utc(lo).isoformat() if lo else None,
                    "to": as_utc(hi).isoformat() if hi else None})
    return out


def _jsonable(v: Any) -> Any:
    if isinstance(v, datetime):
        return as_utc(v).isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return v


@router.get("/db/{table}")
def table_rows(table: str, db: DbDep, equipment_code: str | None = None,
               frm: date | None = None, to: date | None = None,
               limit: int = 200) -> dict[str, Any]:
    if table not in TABLES:
        raise HTTPException(404, "없는 테이블입니다.")
    model, ts_col, eq_col, desc, stage = TABLES[table]
    start, end = _range(frm, to, 3650)
    stmt = select(model).where(ts_col >= start, ts_col <= end)
    codes = _codes(db)
    if equipment_code and eq_col is not None:
        ids = [i for i, c in codes.items() if c == equipment_code]
        stmt = stmt.where(eq_col.in_(ids))
    rows = db.scalars(stmt.order_by(ts_col.desc()).limit(min(max(limit, 1), 500))).all()
    cols = [c.name for c in model.__table__.columns]
    data = []
    for r in rows:
        d = {c: _jsonable(getattr(r, c)) for c in cols}
        if "equipment_id" in d and d["equipment_id"] in codes:
            d["equipment_code"] = codes[d["equipment_id"]]
        data.append(d)
    return {"table": table, "stage": stage, "description": desc, "columns": cols, "rows": data}


@router.get("/export/features.csv")
def export_features(db: DbDep, equipment_code: str | None = None, frm: date | None = None,
                    to: date | None = None) -> StreamingResponse:
    """학습용 표: 윈도우 시각 · 설비 · 운전조건 · 특징들 · 라벨(+ 고장 이력 id)."""
    start, end = _range(frm, to, 3650)
    codes = _codes(db)
    stmt = select(FeatureWindow).where(FeatureWindow.ts_end >= start,
                                       FeatureWindow.ts_end <= end)
    if equipment_code:
        stmt = stmt.where(FeatureWindow.equipment_id.in_(
            [i for i, c in codes.items() if c == equipment_code]))
    rows = db.scalars(stmt.order_by(FeatureWindow.ts_end)).all()
    feats = sorted({k for r in rows for k in (r.features or {})})
    buf = io.StringIO()
    buf.write("﻿")  # 엑셀에서 한글이 깨지지 않게(BOM)
    w = csv.writer(buf)
    w.writerow(["ts_start", "ts_end", "equipment_code", "cell_no", "speed", "running_ratio",
                "work_order_no", *feats, "label", "fault_event_id"])
    for r in rows:
        code = codes.get(r.equipment_id, "")
        cond = r.cond or {}
        w.writerow([as_utc(r.ts_start).isoformat(), as_utc(r.ts_end).isoformat(), code,
                    cell_of(code), cond.get("speed"), cond.get("running_ratio"),
                    cond.get("work_order_no"), *[(r.features or {}).get(f) for f in feats],
                    r.label, r.fault_event_id])
    name = f"pdm_features_{equipment_code or 'all'}_{date.today():%Y%m%d}.csv"
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


# --- AI 로 분석하기 ----------------------------------------------------------------
class AnalysisIn(BaseModel):
    hours: float = Field(default=24.0, gt=0, le=24 * 30)
    cell: int | None = Field(default=None, ge=1, le=4)
    equipment_code: str | None = Field(default=None, max_length=20)
    note: str | None = Field(default=None, max_length=2000)


class NoteIn(BaseModel):
    note: str = Field(max_length=2000)


def _analysis_out(a: PdmAnalysis, full: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": a.id, "created_at": as_utc(a.created_at).isoformat(), "scope": a.scope,
        "provider": a.provider, "model": a.model, "status": a.status, "result": a.result,
        "note": a.note, "error": a.error, "latency_ms": a.latency_ms,
        "input_tokens": a.input_tokens, "output_tokens": a.output_tokens,
        "requested_by": a.requested_by}
    if full:
        out["context"] = a.context
    return out


@router.post("/analysis", status_code=201)
def run_analysis(body: AnalysisIn, request: Request, db: DbDep,
                 actor: ActorDep) -> dict[str, Any]:
    """설비 문제점 진단(키가 있으면 Claude, 없으면 규칙 기반). 결과 · 입력 요약을 기록합니다."""
    rt = getattr(request.app.state, "runtime", None)
    now = rt.now() if rt is not None else datetime.now(UTC)
    rec = analyze(db, now, body.hours, body.cell, body.equipment_code, body.note,
                  actor or "anonymous")
    write_audit(db, "pdm-api", actor or "anonymous", "pdm.analysis", str(rec.id),
                body.model_dump(mode="json"))
    db.commit()
    return _analysis_out(rec)


@router.get("/analysis")
def list_analysis(db: DbDep, limit: int = 30) -> list[dict[str, Any]]:
    rows = db.scalars(select(PdmAnalysis).order_by(PdmAnalysis.id.desc())
                      .limit(min(max(limit, 1), 200)))
    return [_analysis_out(a) for a in rows]


@router.get("/analysis/{aid}")
def get_analysis(aid: int, db: DbDep) -> dict[str, Any]:
    a = db.get(PdmAnalysis, aid)
    if a is None:
        raise HTTPException(404, "분석 기록이 없습니다.")
    return _analysis_out(a, full=True)


@router.patch("/analysis/{aid}")
def note_analysis(aid: int, body: NoteIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    a = db.get(PdmAnalysis, aid)
    if a is None:
        raise HTTPException(404, "분석 기록이 없습니다.")
    a.note = body.note
    write_audit(db, "pdm-api", actor or "anonymous", "pdm.analysis.note", str(aid),
                {"note": body.note[:200]})
    db.commit()
    return _analysis_out(a)
