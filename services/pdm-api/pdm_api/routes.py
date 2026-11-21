"""/api/pdm/* — 건강도, 알람, 추론 이력, 특징, 데이터셋, 모델 레지스트리."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from factory_ai.train import create_dataset, train_models
from factory_common.api import DbDep, decode_actor, write_audit
from factory_common.cells import MAX_CELLS, PDM_ROLES, eq_code
from factory_common.models import (
    DatasetVersion,
    Equipment,
    FeatureWindow,
    InferenceResult,
    MaintenanceOrder,
    ModelRegistry,
    PdmAlert,
)
from factory_common.objstore import ObjectStore

router = APIRouter(prefix="/api/pdm", tags=["pdm"])
# 예지보전 대상: 모든 설비(셀)의 컨베이어 · 델타(데이터가 없는 설비는 학습 · 표시에서 자연히 빠짐)
PDM_EQUIPMENT = tuple(eq_code(r, c) for c in range(1, MAX_CELLS + 1) for r in PDM_ROLES)


def _now(request: Request) -> datetime:
    rt = getattr(request.app.state, "runtime", None)
    now: datetime = rt.gateway.now() if rt is not None else datetime.now(UTC)
    return now


def _store(request: Request) -> ObjectStore:
    store: ObjectStore = request.app.state.object_store
    return store


StoreDep = Annotated[ObjectStore, Depends(_store)]


def health_from_score(score: float | None) -> float:
    if score is None:
        return 1.0
    return round(max(0.0, min(1.0, 1.0 - 0.35 * max(score, 0.0))), 3)


@router.get("/health")
def health(request: Request, db: DbDep) -> list[dict[str, Any]]:
    rt = getattr(request.app.state, "runtime", None)
    out = []
    for code in PDM_EQUIPMENT:
        eq = db.scalar(select(Equipment).where(Equipment.code == code))
        if eq is None:
            continue
        last = db.execute(
            select(InferenceResult, ModelRegistry)
            .join(ModelRegistry, ModelRegistry.id == InferenceResult.model_id)
            .where(InferenceResult.equipment_id == eq.id)
            .order_by(InferenceResult.ts.desc()).limit(1)
        ).first()
        level = "NORMAL"
        if rt is not None and code in rt.engine.states:
            level = rt.engine.states[code].level
        elif last is not None:
            level = last[0].level
        out.append({
            "equipment_code": code, "name": eq.name, "level": level,
            "health": health_from_score(last[0].anomaly_score if last else None),
            "anomaly_score": last[0].anomaly_score if last else None,
            "model": f"{last[1].name} v{last[1].version}" if last else None,
            "ts": last[0].ts.isoformat() if last else None,
        })
    return out


def _alert_out(a: PdmAlert, code: str, mo_no: str | None) -> dict[str, Any]:
    return {"id": a.id, "equipment_code": code, "level": a.level, "message": a.message,
            "evidence": a.evidence, "status": a.status, "created_at": a.created_at.isoformat(),
            "maintenance_order_no": mo_no}


def list_alert_rows(db: Any, status: str | None, limit: int = 100) -> list[dict[str, Any]]:
    stmt = (select(PdmAlert, Equipment.code, MaintenanceOrder.mo_no)
            .join(Equipment, Equipment.id == PdmAlert.equipment_id)
            .join(MaintenanceOrder, MaintenanceOrder.id == PdmAlert.maintenance_order_id,
                  isouter=True)
            .order_by(PdmAlert.id.desc()).limit(limit))
    if status:
        stmt = stmt.where(PdmAlert.status == status)
    return [_alert_out(a, c, m) for a, c, m in db.execute(stmt).all()]


@router.get("/alerts")
def alerts(db: DbDep, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    return list_alert_rows(db, status, min(max(limit, 1), 500))


def _get_alert(db: DbDep, alert_id: int) -> PdmAlert:
    a = db.get(PdmAlert, alert_id)
    if a is None:
        raise HTTPException(404, "알람을 찾을 수 없습니다.")
    return a


def _refresh(request: Request) -> None:
    rt = getattr(request.app.state, "runtime", None)
    if rt is not None:
        rt.refresh_pdm_state()


@router.post("/alerts/{alert_id}/ack")
def ack(alert_id: int, request: Request, db: DbDep,
        x_actor: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    a = _get_alert(db, alert_id)
    if a.status == "OPEN":
        a.status = "ACK"
        write_audit(db, "pdm-api", decode_actor(x_actor) or "anonymous", "pdm.alert.ack", str(alert_id), {})
        db.commit()
    _refresh(request)
    eq = db.get(Equipment, a.equipment_id)
    mo = db.get(MaintenanceOrder, a.maintenance_order_id) if a.maintenance_order_id else None
    return _alert_out(a, eq.code if eq else "", mo.mo_no if mo else None)


class LinkIn(BaseModel):
    maintenance_order_no: str


@router.post("/alerts/{alert_id}/link")
def link(alert_id: int, body: LinkIn, request: Request, db: DbDep,
         x_actor: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    """MES 정비 오더와 알람을 연결합니다(예지보전 → 정비 연동용)."""
    a = _get_alert(db, alert_id)
    mo = db.scalar(select(MaintenanceOrder).where(
        MaintenanceOrder.mo_no == body.maintenance_order_no))
    if mo is None:
        raise HTTPException(404, "정비 오더를 찾을 수 없습니다.")
    a.maintenance_order_id = mo.id
    write_audit(db, "pdm-api", decode_actor(x_actor) or "anonymous", "pdm.alert.link", str(alert_id),
                body.model_dump())
    db.commit()
    _refresh(request)
    return {"id": a.id, "maintenance_order_no": mo.mo_no}


@router.post("/alerts/{alert_id}/close")
def close(alert_id: int, request: Request, db: DbDep,
          x_actor: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    a = _get_alert(db, alert_id)
    a.status = "CLOSED"
    write_audit(db, "pdm-api", decode_actor(x_actor) or "anonymous", "pdm.alert.close", str(alert_id), {})
    db.commit()
    _refresh(request)
    return {"id": a.id, "status": a.status}


def _eq(db: DbDep, code: str) -> Equipment:
    eq = db.scalar(select(Equipment).where(Equipment.code == code))
    if eq is None:
        raise HTTPException(404, "설비를 찾을 수 없습니다.")
    return eq


@router.get("/inference")
def inference(request: Request, db: DbDep, equipment_code: str, minutes: float = 30
              ) -> list[dict[str, Any]]:
    eq = _eq(db, equipment_code)
    since = _now(request) - timedelta(minutes=min(minutes, 7 * 24 * 60))
    rows = db.scalars(select(InferenceResult).where(
        InferenceResult.equipment_id == eq.id, InferenceResult.ts >= since)
        .order_by(InferenceResult.ts)).all()
    return [{"ts": r.ts.isoformat(), "anomaly_score": r.anomaly_score, "level": r.level,
             "predicted_fault": r.predicted_fault, "fault_probs": r.fault_probs} for r in rows]


@router.get("/features")
def features(db: DbDep, equipment_code: str, limit: int = 100) -> list[dict[str, Any]]:
    eq = _eq(db, equipment_code)
    rows = db.scalars(select(FeatureWindow).where(FeatureWindow.equipment_id == eq.id)
                      .order_by(FeatureWindow.ts_start.desc()).limit(min(max(limit, 1), 1000)))
    return [{"id": r.id, "ts_start": r.ts_start.isoformat(), "ts_end": r.ts_end.isoformat(),
             "label": r.label, "features": r.features, "cond": r.cond} for r in rows]


def _ds_out(d: DatasetVersion) -> dict[str, Any]:
    return {"id": d.id, "name": d.name, "start_ts": d.start_ts.isoformat(),
            "end_ts": d.end_ts.isoformat(), "equipment_codes": d.equipment_codes,
            "n_windows": d.n_windows, "label_counts": d.label_counts,
            "created_at": d.created_at.isoformat()}


@router.get("/datasets")
def datasets(db: DbDep) -> list[dict[str, Any]]:
    return [_ds_out(d) for d in db.scalars(select(DatasetVersion)
                                            .order_by(DatasetVersion.id.desc()))]


class DatasetIn(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    minutes: float = Field(default=60, gt=0)
    equipment_codes: list[str] = Field(default_factory=lambda: list(PDM_EQUIPMENT))


@router.post("/datasets", status_code=201)
def new_dataset(body: DatasetIn, request: Request, db: DbDep,
                x_actor: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    end = db.scalar(select(func.max(FeatureWindow.ts_end)))
    if end is None:
        raise HTTPException(409, "아직 특징 데이터가 없습니다.")
    end = end if end.tzinfo else end.replace(tzinfo=UTC)
    start = end - timedelta(minutes=body.minutes)
    name = body.name or f"ds-{end:%Y%m%d-%H%M%S}"
    if db.scalar(select(DatasetVersion.id).where(DatasetVersion.name == name)) is not None:
        raise HTTPException(409, f"이미 있는 데이터셋 이름입니다: {name}")
    ds = create_dataset(db, name, start, end, body.equipment_codes)
    write_audit(db, "pdm-api", decode_actor(x_actor) or "anonymous", "pdm.dataset.create", name,
                body.model_dump())
    db.commit()
    return _ds_out(ds)


def _model_out(m: ModelRegistry, code: str) -> dict[str, Any]:
    return {"id": m.id, "name": m.name, "version": m.version, "kind": m.kind,
            "equipment_code": code, "status": m.status, "metrics": m.metrics,
            "threshold": m.threshold, "dataset_version_id": m.dataset_version_id,
            "created_at": m.created_at.isoformat()}


@router.get("/models")
def models(db: DbDep) -> list[dict[str, Any]]:
    rows = db.execute(select(ModelRegistry, Equipment.code)
                      .join(Equipment, Equipment.id == ModelRegistry.equipment_id)
                      .order_by(ModelRegistry.id.desc())).all()
    return [_model_out(m, c) for m, c in rows]


class TrainIn(BaseModel):
    dataset_version_id: int


@router.post("/models/train", status_code=201)
def train(body: TrainIn, db: DbDep, store: StoreDep,
          x_actor: Annotated[str | None, Header()] = None) -> list[dict[str, Any]]:
    ds = db.get(DatasetVersion, body.dataset_version_id)
    if ds is None:
        raise HTTPException(404, "데이터셋을 찾을 수 없습니다.")
    made = train_models(db, store, ds)
    if not made:
        raise HTTPException(409, "학습할 정상 데이터가 부족합니다(설비별 운전 중 정상 윈도우 20개 이상).")
    write_audit(db, "pdm-api", decode_actor(x_actor) or "anonymous", "pdm.model.train", ds.name,
                body.model_dump())
    db.commit()
    codes = {e.id: e.code for e in db.scalars(select(Equipment))}
    return [_model_out(m, codes[m.equipment_id]) for m in made]


@router.post("/models/{model_id}/promote")
def promote(model_id: int, db: DbDep, x_actor: Annotated[str | None, Header()] = None
            ) -> dict[str, Any]:
    m = db.get(ModelRegistry, model_id)
    if m is None:
        raise HTTPException(404, "모델을 찾을 수 없습니다.")
    for other in db.scalars(select(ModelRegistry).where(
            ModelRegistry.name == m.name, ModelRegistry.status == "PRODUCTION")):
        other.status = "ARCHIVED"
    m.status = "PRODUCTION"
    write_audit(db, "pdm-api", decode_actor(x_actor) or "anonymous", "pdm.model.promote",
                f"{m.name} v{m.version}", {})
    db.commit()
    eq = db.get(Equipment, m.equipment_id)
    return _model_out(m, eq.code if eq else "")


# --- LLM 정비 권고 (factory_ai.llm) ------------------------------------------------
class AdviceIn(BaseModel):
    alert_id: int | None = None
    equipment_code: str | None = None


def _advice_out(row: Any) -> dict[str, Any]:
    return {"id": row.id, "created_at": row.created_at.isoformat() if row.created_at else None,
            "alert_id": row.alert_id, "provider": row.provider, "model": row.model,
            "status": row.status, "advice": row.advice, "error": row.error,
            "latency_ms": row.latency_ms, "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens, "requested_by": row.requested_by}


@router.get("/llm/status")
def llm_status() -> dict[str, Any]:
    """현재 권고 제공자. rules = LLM 미사용(기본), anthropic = Claude."""
    from factory_ai.llm import advisor_from_env

    adv = advisor_from_env()
    return {"provider": adv.provider, "model": adv.model, "llm": adv.provider != "rules",
            "note": "AI 는 권고만 합니다. 정지 · 감속 판단은 PLC 와 사람이 합니다."}


@router.get("/llm/context")
def llm_context(request: Request, db: DbDep, alert_id: int | None = None,
                equipment_code: str | None = None) -> dict[str, Any]:
    """LLM 에 넣는 컨텍스트(JSON) — 외부 LLM · 에이전트 연동에도 그대로 쓸 수 있습니다."""
    from factory_ai.llm import build_context

    if alert_id is None and not equipment_code:
        raise HTTPException(422, "alert_id 또는 equipment_code 가 필요합니다.")
    try:
        return build_context(db, alert_id=alert_id, equipment_code=equipment_code,
                             now=_now(request))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/llm/advice", status_code=201)
def llm_advice_create(body: AdviceIn, request: Request, db: DbDep,
                      x_actor: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    from factory_ai.llm import advisor_from_env, generate_advice

    if body.alert_id is None and not body.equipment_code:
        raise HTTPException(422, "alert_id 또는 equipment_code 가 필요합니다.")
    actor = decode_actor(x_actor) or "anonymous"
    try:
        row = generate_advice(db, advisor_from_env(), alert_id=body.alert_id,
                              equipment_code=body.equipment_code, now=_now(request),
                              requested_by=actor)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    write_audit(db, "pdm-api", actor, "pdm.llm.advice", str(row.id), body.model_dump())
    db.commit()
    return _advice_out(row)


@router.get("/llm/advice")
def llm_advice_list(db: DbDep, alert_id: int | None = None, limit: int = 20
                    ) -> list[dict[str, Any]]:
    from factory_common.models import LlmAdvice

    stmt = select(LlmAdvice).order_by(LlmAdvice.id.desc()).limit(min(max(limit, 1), 200))
    if alert_id is not None:
        stmt = stmt.where(LlmAdvice.alert_id == alert_id)
    return [_advice_out(r) for r in db.scalars(stmt)]
