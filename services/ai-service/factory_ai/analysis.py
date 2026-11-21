"""'AI 로 분석하기': 예지보전 DB(특징 · 추론 · 알람 · 정비 · 모델)를 설비별로 요약해 문제점을 진단합니다.

- 컨텍스트는 설비 · 기간별 통계(기준 구간 대비 최근 변화, 이상 점수 추세, 알람 · 정비 이력)이며
  **고장 주입 라벨은 넣지 않습니다**(정답 누설 방지 — 블라인드 고장 실습이 의미 있게).
- 제공자: 등록한 키(또는 .env)가 있으면 Claude(구조화 출력), 없으면 규칙 기반. 
  결과는 pdm_analysis 에 남습니다.
- 불변 원칙 4: 진단 · 권고만 합니다. 정지 · 감속은 PLC 와 사람이 판단합니다.
"""

import json
import statistics
import time
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_ai import llm_client
from factory_ai.infer import FEATURE_KO
from factory_ai.llm import RULES
from factory_common.cells import PDM_ROLES, cell_of, equipment_label, role_of
from factory_common.db import as_utc
from factory_common.models import (
    Equipment,
    FeatureWindow,
    InferenceResult,
    MaintenanceOrder,
    ModelRegistry,
    PdmAlert,
    PdmAnalysis,
)

Level = Literal["NORMAL", "WATCH", "WARNING", "CRITICAL"]
LEVEL_RANK = {"NORMAL": 0, "WATCH": 1, "WARNING": 2, "CRITICAL": 3}


class Finding(BaseModel):
    equipment_code: str
    severity: Level
    problem: str = Field(description="문제 한 줄")
    evidence: list[str] = Field(description="근거(특징 · 점수 · 알람, 수치 포함)")
    likely_causes: list[str]
    recommended_actions: list[str]


class PdmDiagnosis(BaseModel):
    """설비 진단 결과(구조화 출력)."""

    summary: str = Field(description="전체 요약 2~3문장")
    overall: Level
    findings: list[Finding]
    healthy: list[str] = Field(description="이상 근거가 없는 설비 코드")
    data_notes: str = Field(description="데이터 부족 · 불확실성 · 추가로 필요한 데이터")
    next_steps: list[str] = Field(description="다음 확인 · 조치 순서")


SYSTEM_PROMPT = """당신은 교육용 스마트 미니팩토리의 예지보전 분석가입니다.
설비(#n)는 공급 컨베이어(CONV-0n)와 델타 로봇(DELTA-0n, 흡착 패드 · 진공)을 예지보전 대상으로 합니다.
입력은 설비별 특징 통계(기준 구간 대비 최근 변화), 이상 점수(IsolationForest+z, 1.0 이상이 이상),
알람 · 정비 이력입니다. 고장 정답 라벨은 주어지지 않습니다.
- 수치 근거로만 판단하고, 근거가 약하면 WATCH 이하로 두고 data_notes 에 적습니다.
- 권고만 합니다. 정지 · 감속은 PLC 와 사람이 판단하며, 안전 회로 우회는 권하지 않습니다. 정비는 LOTO 후 수행.
- 한국어로, 현장 작업자가 따라 할 수 있게 구체적으로 씁니다."""


def _stats(values: list[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    return statistics.fmean(values), statistics.pstdev(values) if len(values) > 1 else 0.0


def build_context(db: Session, now: datetime, hours: float = 24.0, cell: int | None = None,
                  equipment_code: str | None = None) -> dict[str, Any]:
    end = as_utc(now)
    start = end - timedelta(hours=hours)
    eqs = [e for e in db.scalars(select(Equipment).order_by(Equipment.code))
           if role_of(e.code) in PDM_ROLES and (cell is None or cell_of(e.code) == cell)
           and (equipment_code is None or e.code == equipment_code)]
    out = []
    for eq in eqs:
        wins = db.scalars(select(FeatureWindow).where(
            FeatureWindow.equipment_id == eq.id, FeatureWindow.ts_end >= start,
            FeatureWindow.ts_end <= end).order_by(FeatureWindow.ts_end)).all()
        wins = [w for w in wins if not (w.cond or {}).get("skip_reason")]
        infers = db.scalars(select(InferenceResult).where(
            InferenceResult.equipment_id == eq.id, InferenceResult.ts >= start,
            InferenceResult.ts <= end).order_by(InferenceResult.ts)).all()
        n = len(wins)
        base, recent = wins[: max(n // 3, 1)], wins[-min(12, n):] if n else []
        feats: dict[str, Any] = {}
        for k in sorted({k for w in wins for k in (w.features or {})}):
            b_mean, b_std = _stats([w.features[k] for w in base if k in w.features])
            r_mean, _ = _stats([w.features[k] for w in recent if k in w.features])
            z = (r_mean - b_mean) / b_std if b_std > 1e-9 else 0.0
            feats[k] = {"label": FEATURE_KO.get(k, k), "baseline": round(b_mean, 4),
                        "recent": round(r_mean, 4), "z_vs_baseline": round(z, 2),
                        "ratio": round(r_mean / b_mean, 3) if abs(b_mean) > 1e-9 else None}
        scores = [r.anomaly_score for r in infers]
        tail = scores[-24:]
        slope = 0.0
        if len(tail) >= 4:
            xs = list(range(len(tail)))
            mx, my = statistics.fmean(xs), statistics.fmean(tail)
            den = sum((x - mx) ** 2 for x in xs)
            slope = sum((x - mx) * (y - my) for x, y in zip(xs, tail, strict=True)) / den
        last = infers[-1] if infers else None
        alerts = db.scalars(select(PdmAlert).where(PdmAlert.equipment_id == eq.id,
                                                   PdmAlert.created_at >= start)
                            .order_by(PdmAlert.id.desc()).limit(5)).all()
        mos = db.scalars(select(MaintenanceOrder).where(MaintenanceOrder.equipment_id == eq.id)
                         .order_by(MaintenanceOrder.id.desc()).limit(5)).all()
        model = db.scalar(select(ModelRegistry).where(
            ModelRegistry.equipment_id == eq.id, ModelRegistry.kind == "anomaly",
            ModelRegistry.status == "PRODUCTION"))
        out.append({
            "equipment_code": eq.code, "name_ko": equipment_label(eq.code),
            "cell_no": cell_of(eq.code), "windows": n,
            "operating": {"running_ratio_mean": round(_stats(
                [float((w.cond or {}).get("running_ratio", 0)) for w in wins])[0], 3)},
            "features": feats,
            "anomaly_score": {"count": len(scores),
                              "mean": round(statistics.fmean(scores), 3) if scores else None,
                              "max": round(max(scores), 3) if scores else None,
                              "last": round(scores[-1], 3) if scores else None,
                              "over_1_count": sum(1 for s in scores if s >= 1.0),
                              "trend_per_window": round(slope, 4),
                              "last_level": last.level if last else None,
                              "predicted_fault": last.predicted_fault if last else None},
            "alerts": [{"level": a.level, "message": a.message, "status": a.status,
                        "created_at": as_utc(a.created_at).isoformat(),
                        "evidence": a.evidence} for a in alerts],
            "maintenance": [{"mo_no": m.mo_no, "status": m.status, "source": m.source,
                             "description": m.description} for m in mos],
            "model": {"name": model.name, "version": model.version} if model else None,
        })
    return {"generated_at": end.isoformat(), "hours": hours,
            "scope": {"cell": cell, "equipment_code": equipment_code}, "equipment": out}


def _severity(eq: dict[str, Any]) -> Level:
    s = eq["anomaly_score"]
    open_alerts = [a for a in eq["alerts"] if a["status"] != "CLOSED"]
    if any(a["level"] == "CRITICAL" for a in open_alerts) or (s["max"] or 0) >= 2.0:
        return "CRITICAL"
    if open_alerts or (s["over_1_count"] or 0) >= 3:
        return "WARNING"
    big = [f for f in eq["features"].values() if abs(f["z_vs_baseline"]) >= 3]
    if big or (s["last"] or 0) >= 0.7 or s["trend_per_window"] >= 0.02:
        return "WATCH"
    return "NORMAL"


def rules_diagnose(ctx: dict[str, Any]) -> PdmDiagnosis:
    findings: list[Finding] = []
    healthy: list[str] = []
    thin: list[str] = []
    for eq in ctx["equipment"]:
        if eq["windows"] < 12:
            thin.append(eq["equipment_code"])
        sev = _severity(eq)
        if sev == "NORMAL":
            healthy.append(eq["equipment_code"])
            continue
        top = sorted(eq["features"].items(), key=lambda kv: -abs(kv[1]["z_vs_baseline"]))[:3]
        top = [(k, f) for k, f in top if abs(f["z_vs_baseline"]) >= 2] or top[:1]
        s = eq["anomaly_score"]
        evidence = ([f"이상 점수 최근 {s['last']} · 최대 {s['max']} · 1.0 이상 {s['over_1_count']}회"
                     f" · 추세 {s['trend_per_window']:+.3f}/윈도우"] if s["count"] else
                    ["이상 점수 없음(운영 모델 학습 전) — 특징 변화로만 판단"])
        evidence += [f"{f['label']}: 기준 {f['baseline']} → 최근 {f['recent']} (z {f['z_vs_baseline']:+})"
                     for _, f in top]
        evidence += [f"알람: {a['message']}" for a in eq["alerts"][:2]]
        causes = [RULES.get(k, (f"{f['label']} 변화", ""))[0] for k, f in top]
        actions = ["에너지 차단(LOTO) 후 점검", *dict.fromkeys(
            RULES.get(k, ("", f"{f['label']} 관련 부위 점검"))[1] for k, f in top)]
        findings.append(Finding(
            equipment_code=eq["equipment_code"], severity=sev,
            problem=f"{eq['name_ko']}: " + ", ".join(causes[:2]) + " 징후", evidence=evidence,
            likely_causes=causes, recommended_actions=[a for a in actions if a]))
    findings.sort(key=lambda f: -LEVEL_RANK[f.severity])
    overall: Level = findings[0].severity if findings else "NORMAL"
    summary = (f"분석 대상 {len(ctx['equipment'])}개 설비 중 {len(findings)}개에서 이상 징후가 보입니다."
               if findings else f"분석 대상 {len(ctx['equipment'])}개 설비 모두 이상 근거가 없습니다.")
    if findings:
        summary += f" 가장 시급: {findings[0].problem}."
    return PdmDiagnosis(
        summary=summary, overall=overall, findings=findings, healthy=healthy,
        data_notes=("데이터가 적은 설비: " + ", ".join(thin) + ". " if thin else "")
        + "규칙 기반 진단입니다(LLM 미사용). API 키를 등록하면 Claude 가 같은 데이터로 진단합니다.",
        next_steps=["시급도 높은 설비부터 정비 오더 확인 · 현장 점검",
                    "정비 후 이상 점수가 1.0 아래로 돌아오는지 추세 확인"] if findings else
        ["정기 점검 주기 유지, 추세 관찰"])


def claude_diagnose(ctx: dict[str, Any]) -> tuple[PdmDiagnosis, dict[str, int]]:
    client = llm_client.client()
    if client is None:
        raise RuntimeError("Claude 를 쓸 수 없습니다(키 없음).")
    schema = PdmDiagnosis.model_json_schema()
    response = client.messages.create(
        model=llm_client.model_name(), max_tokens=16000, system=SYSTEM_PROMPT,
        thinking={"type": "adaptive"},
        messages=[{"role": "user", "content": "다음 예지보전 데이터로 설비 문제점을 진단하세요.\n\n"
                   + json.dumps(ctx, ensure_ascii=False, default=str)}],
        output_config={"format": {"type": "json_schema", "schema": schema}})
    if response.stop_reason == "refusal":
        raise RuntimeError("모델이 답변을 거절했습니다.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    usage = {"input_tokens": response.usage.input_tokens,
             "output_tokens": response.usage.output_tokens}
    return PdmDiagnosis.model_validate_json(text), usage


def analyze(db: Session, now: datetime, hours: float = 24.0, cell: int | None = None,
            equipment_code: str | None = None, note: str | None = None,
            requested_by: str = "anonymous") -> PdmAnalysis:
    ctx = build_context(db, now, hours, cell, equipment_code)
    provider, _key, _src = llm_client.resolve()
    started = time.perf_counter()
    status, error, model = "OK", None, "rules-v1"
    usage: dict[str, int] = {}
    if provider == "anthropic":
        try:
            result, usage = claude_diagnose(ctx)
            model = llm_client.model_name()
        except Exception as e:  # noqa: BLE001 — 외부 호출 실패 시 규칙 기반으로 대체
            status, error, provider = "FALLBACK", f"{type(e).__name__}: {e}"[:400], "rules"
            result = rules_diagnose(ctx)
    else:
        result = rules_diagnose(ctx)
    rec = PdmAnalysis(
        scope={"hours": hours, "cell": cell, "equipment_code": equipment_code},
        provider=provider, model=model, status=status, context=ctx,
        result=result.model_dump(), note=note, error=error, requested_by=requested_by[:80],
        latency_ms=int((time.perf_counter() - started) * 1000),
        input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"))
    db.add(rec)
    db.commit()
    return rec
