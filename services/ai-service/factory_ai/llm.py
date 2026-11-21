"""예지보전 LLM 연결부: 알람 · 추론 · 특징 · 정비 이력을 컨텍스트로 묶어 정비 권고를 만듭니다.

- 제공자(LLM_PROVIDER): ``rules``(기본, 외부 호출 없음) / ``anthropic``(Claude). 같은 컨텍스트 · 같은 출력
  형식(MaintenanceAdvice)이라 제공자만 바꾸면 됩니다. 새 제공자는 Advisor 프로토콜만 구현하면 됩니다.
- 모든 요청은 llm_advice 테이블에 컨텍스트 · 프롬프트 · 응답과 함께 남습니다(재현 · 평가용).
- 불변 원칙 4: LLM 은 권고만 합니다. 결과는 사람이 정비 오더로 판단하며, PLC 정지 · 감속에 쓰지 않습니다.
- 학습 라벨(fault_injection_event)은 컨텍스트에 넣지 않습니다(정답 누설 방지).
"""

import json
import os
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_ai import llm_client
from factory_ai.infer import FEATURE_KO
from factory_common.cells import equipment_label
from factory_common.equipment import FAULT_LABEL_KO
from factory_common.models import (
    Equipment,
    FeatureWindow,
    InferenceResult,
    LlmAdvice,
    MaintenanceOrder,
    PdmAlert,
)

DEFAULT_MODEL = "claude-opus-5-5"
Effort = Literal["low", "medium", "high", "xhigh", "max"]


class MaintenanceAdvice(BaseModel):
    """정비 권고(구조화 출력). 화면 · 정비 오더 설명에 그대로 씁니다."""

    summary: str = Field(description="상황 요약 1~2문장(한국어)")
    urgency: Literal["LOW", "MEDIUM", "HIGH"]
    likely_causes: list[str] = Field(description="가능성 높은 원인(근거 특징과 함께)")
    recommended_actions: list[str] = Field(description="현장 점검 · 정비 조치 순서")
    checks_before_restart: list[str] = Field(description="재가동 전 확인 사항")
    notes: str = Field(description="불확실성 · 추가로 필요한 데이터")


SYSTEM_PROMPT = """당신은 교육용 스마트 미니팩토리의 설비 보전 엔지니어를 돕는 조언자입니다.
설비(#n, 1~4대 동일 구성): 공급 컨베이어(CONV-0n, 모터 · 벨트) → 카메라 검출 → 델타 로봇(DELTA-0n, 흡착 패드)
→ 포장박스 → UR3 → 적재함. 예지보전 모델(IsolationForest + z-점수)의 알람과 근거를 받습니다.

원칙:
- 권고만 합니다. 라인 정지 · 감속은 PLC 와 사람이 판단합니다. 안전 회로(비상정지 · 도어 · 인터락)를
  우회하거나 해제하라는 조언은 하지 않습니다. 정비는 에너지 차단(LOTO) 후 수행하도록 안내합니다.
- 주어진 데이터에 근거해 답하고, 근거가 약하면 notes 에 무엇이 더 필요한지 적습니다.
- 한국어로, 현장 작업자가 바로 따라 할 수 있게 구체적으로 씁니다."""


# ------------------------------------------------------------------ 컨텍스트
def build_context(db: Session, *, alert_id: int | None = None,
                  equipment_code: str | None = None, now: datetime | None = None
                  ) -> dict[str, Any]:
    """알람(또는 설비) 기준 컨텍스트. LLM 입력이자 외부 연동(API)용 JSON."""
    alert = db.get(PdmAlert, alert_id) if alert_id is not None else None
    if alert_id is not None and alert is None:
        raise LookupError("알람을 찾을 수 없습니다.")
    if alert is not None:
        eq = db.get(Equipment, alert.equipment_id)
    else:
        eq = db.scalar(select(Equipment).where(Equipment.code == equipment_code))
    if eq is None:
        raise LookupError("설비를 찾을 수 없습니다.")

    infers = db.scalars(select(InferenceResult).where(InferenceResult.equipment_id == eq.id)
                        .order_by(InferenceResult.ts.desc()).limit(24)).all()
    windows = db.scalars(select(FeatureWindow).where(FeatureWindow.equipment_id == eq.id)
                         .order_by(FeatureWindow.ts_end.desc()).limit(3)).all()
    mos = db.scalars(select(MaintenanceOrder).where(MaintenanceOrder.equipment_id == eq.id)
                     .order_by(MaintenanceOrder.id.desc()).limit(5)).all()
    others = db.scalars(select(PdmAlert).where(PdmAlert.equipment_id == eq.id)
                        .order_by(PdmAlert.id.desc()).limit(5)).all()
    latest = windows[0] if windows else None
    return {
        "generated_at": (now.isoformat() if now else None),
        "equipment": {"code": eq.code, "name": eq.name,
                      "name_ko": equipment_label(eq.code)},
        "alert": None if alert is None else {
            "id": alert.id, "level": alert.level, "message": alert.message,
            "status": alert.status, "created_at": alert.created_at.isoformat(),
            "evidence": alert.evidence,
        },
        "inference_recent": [
            {"ts": r.ts.isoformat(), "anomaly_score": round(r.anomaly_score, 3), "level": r.level,
             "predicted_fault": r.predicted_fault,
             "predicted_fault_ko": FAULT_LABEL_KO.get(r.predicted_fault or "", None),
             "fault_probs": r.fault_probs}
            for r in reversed(infers)
        ],
        "features_latest": None if latest is None else {
            "window_end": latest.ts_end.isoformat(),
            "values": {k: round(v, 4) for k, v in sorted(latest.features.items())},
            "labels_ko": {k: FEATURE_KO.get(k, k) for k in latest.features},
            "operating_condition": {k: v for k, v in latest.cond.items() if k != "skip_reason"},
        },
        "recent_alerts": [{"id": a.id, "level": a.level, "message": a.message,
                           "status": a.status, "created_at": a.created_at.isoformat()}
                          for a in others],
        "maintenance_history": [{"mo_no": m.mo_no, "status": m.status, "source": m.source,
                                 "description": m.description,
                                 "created_at": m.created_at.isoformat()} for m in mos],
    }


def render_prompt(ctx: dict[str, Any]) -> str:
    return ("다음은 설비 상태 데이터(JSON)입니다. 정비 권고를 MaintenanceAdvice 형식으로 작성하세요.\n\n"
            + json.dumps(ctx, ensure_ascii=False, indent=1))


# ------------------------------------------------------------------ 제공자
@dataclass
class AdviceResult:
    status: Literal["OK", "ERROR", "REFUSED"]
    advice: MaintenanceAdvice | None
    raw: str | None = None
    error: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class Advisor(Protocol):
    provider: str
    model: str

    def advise(self, ctx: dict[str, Any], prompt: str) -> AdviceResult: ...


# 근거 특징 → (원인, 조치). 규칙 기반 권고(기본 제공자)와 LLM 이 없을 때의 대체 응답.
RULES: dict[str, tuple[str, str]] = {
    "vib_rms": ("모터 · 롤러 회전부 진동 증가", "모터 고정 볼트 · 커플링 정렬 점검, 롤러 회전 소음 확인"),
    "vib_kurtosis": ("베어링 초기 결함(충격성 진동)",
                     "모터 · 롤러 베어링 소음 · 발열 점검, 그리스 상태 확인"),
    "vib_crest": ("베어링 · 기어 충격 성분", "베어링 점검 및 교체 준비"),
    "vib_band_0_50": ("회전체 불균형 · 정렬 불량", "풀리 · 커플링 정렬, 회전체 이물 부착 확인"),
    "vib_band_50_200": ("벨트 장력 · 사행 이상", "벨트 장력 · 트래킹 조정"),
    "vib_band_200_500": ("베어링 결함 주파수 대역 증가", "베어링 상태 점검, 교체 일정 수립"),
    "vib_band_500_1000": ("고주파 마찰 · 윤활 부족", "윤활 상태 확인, 이물 유입 점검"),
    "current_mean": ("모터 부하 증가(마찰 · 벨트 장력)", "벨트 장력 · 롤러 마찰 점검, 과부하 원인 제거"),
    "current_std": ("부하 변동(벨트 슬립 · 걸림)", "벨트 슬립 · 이물 걸림 확인"),
    "temp_mean": ("구동부 발열", "냉각 · 통풍 확인, 베어링 발열 측정"),
    "belt_offset_abs": ("벨트 사행", "벨트 트래킹 조정, 롤러 평행도 점검"),
    "belt_wear": ("벨트 표면 마모", "벨트 마모 상태 확인, 교체 시기 계획"),
    "motor_hotspot": ("모터 국부 과열(베어링 쪽)", "열화상 재측정, 베어링 · 축 정렬 점검"),
    "vacuum_mean": ("진공 저하(누설)", "진공 배관 · 피팅 누설 점검, 이젝터 필터 청소"),
    "pick_fail_rate": ("흡착 실패 증가", "흡착 패드 상태 · 진공압 확인, 픽 위치 보정 점검"),
    "pad_contamination": ("흡착 패드 오염", "흡착 패드 세척 또는 교체"),
    "air_pressure_mean": ("공급 에어압 저하", "레귤레이터 · 컴프레서 · 배관 누설 점검"),
}


class RuleAdvisor:
    """외부 호출 없이 근거 특징으로 권고를 만듭니다(기본 · 대체 제공자)."""

    provider = "rules"
    model = "rules-v1"

    def advise(self, ctx: dict[str, Any], prompt: str) -> AdviceResult:
        alert = ctx.get("alert") or {}
        evidence = alert.get("evidence") or []
        if not evidence:
            return AdviceResult("OK", MaintenanceAdvice(
                summary=f"{ctx['equipment']['name_ko']}: 열린 예지보전 알람이 없습니다 — 이상 근거 없음.",
                urgency="LOW",
                likely_causes=["현재 이상 징후 없음(최근 추론 점수 정상 범위)"],
                recommended_actions=["정기 점검 주기 유지", "추세(진동 · 전류 · 온도 · 비전 측정값) 관찰"],
                checks_before_restart=["해당 없음(운전 중)"],
                notes="알람이 생기면 그 알람으로 다시 권고를 받으세요. 규칙 기반 권고입니다(LLM 미사용).",
            ))
        causes, actions = [], []
        for ev in evidence:
            cause, action = RULES.get(ev["feature"], (f"{ev.get('label', ev['feature'])} 이상",
                                                      "해당 항목 점검"))
            z = ev.get("z")
            causes.append(f"{cause} (근거: {ev.get('label', ev['feature'])}"
                          + (f", z={z}" if z else "") + ")")
            actions.append(action)
        level = alert.get("level", "NORMAL")
        urgency: Literal["LOW", "MEDIUM", "HIGH"] = (
            "HIGH" if level == "CRITICAL" else "MEDIUM" if level == "WARNING" else "LOW")
        name = ctx["equipment"]["name_ko"]
        probs = (ctx.get("inference_recent") or [{}])[-1].get("fault_probs") or {}
        guess = max(probs, key=lambda k: probs[k]) if probs else None
        summary = f"{name}: {alert.get('message', '최근 상태 점검')}"
        if guess:
            summary += f" — 분류 모델은 '{FAULT_LABEL_KO.get(guess, guess)}' 가능성을 가장 높게 봅니다."
        return AdviceResult("OK", MaintenanceAdvice(
            summary=summary, urgency=urgency,
            likely_causes=causes or ["뚜렷한 근거 특징 없음"],
            recommended_actions=["에너지 차단(LOTO) 후 점검", *dict.fromkeys(actions)],
            checks_before_restart=["보호 커버 · 안전 도어 복구", "수동 운전으로 이상음 · 진동 확인",
                                   "예지보전 점수가 정상 범위로 돌아오는지 확인"],
            notes="규칙 기반 권고입니다(LLM 미사용). LLM_PROVIDER=anthropic 으로 바꾸면 Claude 가 같은 "
                  "데이터로 권고를 작성합니다.",
        ))


class AnthropicAdvisor:
    """Claude(Anthropic Messages API) — 구조화 출력(JSON 스키마)으로 MaintenanceAdvice 를 받습니다.

    인증은 SDK 기본 순서(ANTHROPIC_API_KEY 등, .env)에 따릅니다. 거절(refusal) 시 서버 측
    대체 모델(fallbacks='default')이 이어서 답하고, 그래도 거절이면 REFUSED 로 기록합니다.
    """

    provider = "anthropic"

    def __init__(self, model: str = DEFAULT_MODEL, effort: Effort = "medium",
                 timeout_s: float = 120.0, api_key: str | None = None) -> None:
        self.model = model
        self.effort = effort
        self.timeout_s = timeout_s
        self.api_key = api_key

    def advise(self, ctx: dict[str, Any], prompt: str) -> AdviceResult:
        try:
            import anthropic
        except ImportError:
            return AdviceResult("ERROR", None, error="anthropic 패키지가 설치되어 있지 않습니다.")
        client = anthropic.Anthropic(api_key=self.api_key, timeout=self.timeout_s)
        schema = MaintenanceAdvice.model_json_schema()
        schema["additionalProperties"] = False
        try:
            response = client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": prompt}],
                output_config={"effort": self.effort,
                               "format": {"type": "json_schema", "schema": schema}},
            )
        except anthropic.AuthenticationError:
            return AdviceResult("ERROR", None, error="API 키 인증 실패(ANTHROPIC_API_KEY 확인)")
        except anthropic.RateLimitError:
            return AdviceResult("ERROR", None, error="요청 한도 초과 — 잠시 후 다시 시도")
        except anthropic.APIStatusError as e:
            return AdviceResult("ERROR", None, error=f"API 오류 {e.status_code}: {e.message}"[:400])
        except anthropic.APIConnectionError:
            return AdviceResult("ERROR", None, error="네트워크 연결 실패")
        except TypeError as e:  # 인증 정보 없음(SDK 가 요청 전에 거부)
            if "authentication" not in str(e):
                raise
            return AdviceResult("ERROR", None, error="Claude 인증 정보가 없습니다 — .env 에 "
                                "ANTHROPIC_API_KEY 를 넣거나 `ant auth login` 후 다시 시도")
        usage = response.usage
        tokens = (usage.input_tokens, usage.output_tokens)
        if response.stop_reason == "refusal":
            return AdviceResult("REFUSED", None, error="모델이 답변을 거절했습니다.",
                                input_tokens=tokens[0], output_tokens=tokens[1])
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            advice = MaintenanceAdvice.model_validate_json(text)
        except ValueError as e:
            return AdviceResult("ERROR", None, raw=text, error=f"응답 형식 오류: {e}"[:400],
                                input_tokens=tokens[0], output_tokens=tokens[1])
        return AdviceResult("OK", advice, raw=text, input_tokens=tokens[0],
                            output_tokens=tokens[1])


def advisor_from_env() -> Advisor:
    """제공자 결정은 llm_client.resolve(등록한 키 파일 → .env → 규칙). LLM_MODEL, LLM_EFFORT."""
    provider, key, _ = llm_client.resolve()
    if provider == "anthropic":
        return AnthropicAdvisor(model=llm_client.model_name(),
                                effort=cast(Effort, os.environ.get("LLM_EFFORT") or "medium"),
                                api_key=key)
    return RuleAdvisor()


def generate_advice(db: Session, advisor: Advisor, *, alert_id: int | None = None,
                    equipment_code: str | None = None, now: datetime | None = None,
                    requested_by: str = "system") -> LlmAdvice:
    """컨텍스트 → 권고 → llm_advice 기록(커밋). LLM 이 실패하면 규칙 기반 권고를 함께 남깁니다."""
    ctx = build_context(db, alert_id=alert_id, equipment_code=equipment_code, now=now)
    prompt = render_prompt(ctx)
    t0 = time.perf_counter()
    result = advisor.advise(ctx, prompt)
    latency = int((time.perf_counter() - t0) * 1000)
    advice = result.advice
    if advice is None and advisor.provider != "rules":
        advice = RuleAdvisor().advise(ctx, prompt).advice  # 화면에는 대체 권고를 보여 줌
    eq = db.scalar(select(Equipment).where(Equipment.code == ctx["equipment"]["code"]))
    row = LlmAdvice(
        equipment_id=eq.id if eq else None, alert_id=(ctx["alert"] or {}).get("id"),
        provider=advisor.provider, model=advisor.model, status=result.status, context=ctx,
        prompt=prompt, advice=advice.model_dump() if advice else None, raw_response=result.raw,
        error=result.error, latency_ms=latency, input_tokens=result.input_tokens,
        output_tokens=result.output_tokens, requested_by=requested_by,
    )
    db.add(row)
    db.commit()
    return row
