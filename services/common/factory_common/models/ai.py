"""AI 계층 테이블 (CLAUDE.md 6.4).

추적 경로: 원시(sensor_reading, vibration_window) → feature_window → dataset_version
          → model_registry → inference_result → pdm_alert (→ maintenance_order)
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from factory_common.models.base import Base, now_col


class FaultInjectionEvent(Base):
    """고장 주입 이력 — 라벨의 출처."""

    __tablename__ = "fault_injection_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    fault_type: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[float]  # 목표(최종) 강도
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # manual = 화면 · API 로 주입, scheduled = 설정(maintenance_sim)으로 무작위 발생한 유지보수 포인트
    source: Mapped[str] = mapped_column(String(20), default="manual", server_default="manual",
                                        index=True)
    ramp_s: Mapped[float | None]  # 열화 진행 시간(초). None/0 = 즉시 목표 강도
    start_severity: Mapped[float | None]
    # 정비 오더 완료로 해소된 경우 그 정비 오더(정비 수행 = 라벨 종료)
    resolved_by_mo_id: Mapped[int | None] = mapped_column(ForeignKey("maintenance_order.id"))
    # 블라인드 주입: 실습생이 알람 · 데이터로 찾아내야 하므로 해소 전까지 유형 · 강도를 화면에 숨김
    blind: Mapped[bool] = mapped_column(default=False, server_default="0")


class FeatureWindow(Base):
    __tablename__ = "feature_window"
    __table_args__ = (UniqueConstraint("equipment_id", "ts_start"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    line_id: Mapped[str] = mapped_column(String(40))
    ts_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    ts_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    features: Mapped[dict[str, float]] = mapped_column(JSON)
    cond: Mapped[dict[str, Any]] = mapped_column(JSON)  # 운전조건(속도, 가동 비율, 작업오더)
    label: Mapped[str] = mapped_column(String(40), index=True, default="normal")
    fault_event_id: Mapped[int | None] = mapped_column(ForeignKey("fault_injection_event.id"))
    n_raw: Mapped[int] = mapped_column(default=0)  # 근거 원시 레코드 수


class DatasetVersion(Base):
    """학습 데이터 스냅샷 정의(기간·설비·라벨 규칙). 실제 행은 feature_window 에서 조건으로 재현합니다."""

    __tablename__ = "dataset_version"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    start_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    equipment_codes: Mapped[list[str]] = mapped_column(JSON)
    label_rule: Mapped[dict[str, Any]] = mapped_column(JSON)
    n_windows: Mapped[int]
    label_counts: Mapped[dict[str, int]] = mapped_column(JSON)
    created_at: Mapped[datetime] = now_col()


class ModelRegistry(Base):
    __tablename__ = "model_registry"
    __table_args__ = (UniqueConstraint("name", "version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), index=True)
    version: Mapped[int]
    kind: Mapped[str] = mapped_column(String(20))  # anomaly / classifier
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    dataset_version_id: Mapped[int] = mapped_column(ForeignKey("dataset_version.id"), index=True)
    feature_names: Mapped[list[str]] = mapped_column(JSON)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON)
    threshold: Mapped[float | None]
    artifact_key: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), index=True)  # CANDIDATE / PRODUCTION / ARCHIVED
    created_at: Mapped[datetime] = now_col()


class InferenceResult(Base):
    __tablename__ = "inference_result"

    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), primary_key=True)
    model_id: Mapped[int] = mapped_column(ForeignKey("model_registry.id"), primary_key=True)
    feature_window_id: Mapped[int] = mapped_column(ForeignKey("feature_window.id"), index=True)
    anomaly_score: Mapped[float]  # 1.0 이상 = 임계 초과
    level: Mapped[str] = mapped_column(String(20))  # NORMAL / WARNING / CRITICAL
    predicted_fault: Mapped[str | None] = mapped_column(String(40))
    fault_probs: Mapped[dict[str, float] | None] = mapped_column(JSON)
    rul_hours: Mapped[float | None]  # RUL 추정(선택, 현재 미사용)


class PdmAlert(Base):
    __tablename__ = "pdm_alert"

    id: Mapped[int] = mapped_column(primary_key=True)
    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), index=True)
    level: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(String(200))
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSON)  # 근거 특징
    model_id: Mapped[int | None] = mapped_column(ForeignKey("model_registry.id"))
    inference_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    maintenance_order_id: Mapped[int | None] = mapped_column(ForeignKey("maintenance_order.id"))
    status: Mapped[str] = mapped_column(String(20), index=True, default="OPEN")  # OPEN/ACK/CLOSED
    created_at: Mapped[datetime] = now_col()


class LlmAdvice(Base):
    """LLM(또는 규칙 기반) 정비 권고 기록. AI 는 권고만 합니다(불변 원칙 4) — 정지 · 감속 판단은 PLC.

    재현 · 평가용으로 입력 컨텍스트와 프롬프트 · 응답을 모두 남깁니다.
    """

    __tablename__ = "llm_advice"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = now_col()
    equipment_id: Mapped[int | None] = mapped_column(ForeignKey("equipment.id"), index=True)
    alert_id: Mapped[int | None] = mapped_column(ForeignKey("pdm_alert.id"), index=True)
    provider: Mapped[str] = mapped_column(String(40))  # rules / anthropic / ...
    model: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))  # OK / ERROR / REFUSED
    context: Mapped[dict[str, Any]] = mapped_column(JSON)  # 입력(설비 · 알람 · 특징 · 이력)
    prompt: Mapped[str] = mapped_column(Text)
    advice: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # 구조화된 권고(MaintenanceAdvice)
    raw_response: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(String(400))
    latency_ms: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    requested_by: Mapped[str] = mapped_column(String(80), default="system")


class PdmAnalysis(Base):
    """'AI 로 분석하기' 기록: 예지보전 DB(특징 · 추론 · 알람 · 정비 이력)를 요약해 설비 문제점을 진단.

    AI 는 진단 · 권고만 합니다(불변 원칙 4). 입력 요약(context)과 결과를 함께 남겨 재현 · 평가합니다.
    """

    __tablename__ = "pdm_analysis"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = now_col(index=True)
    scope: Mapped[dict[str, Any]] = mapped_column(JSON)  # 대상 설비 · 기간
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20))  # OK / ERROR
    context: Mapped[dict[str, Any]] = mapped_column(JSON)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # 구조화된 진단
    note: Mapped[str | None] = mapped_column(Text)  # 사용자가 남긴 메모
    error: Mapped[str | None] = mapped_column(String(400))
    latency_ms: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    requested_by: Mapped[str] = mapped_column(String(80), default="system")


class AiConversation(Base):
    """AI 에이전트 대화(ERP · MES 도우미, AI 생산계획). 메시지는 순서대로 JSON 배열로 저장."""

    __tablename__ = "ai_conversation"

    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(20), index=True)  # ERP / MES / PLAN / PDM
    title: Mapped[str] = mapped_column(String(200))
    messages: Mapped[list[dict[str, Any]]] = mapped_column(JSON)
    created_by: Mapped[str] = mapped_column(String(80), default="system")
    created_at: Mapped[datetime] = now_col(index=True)
    updated_at: Mapped[datetime] = now_col()
