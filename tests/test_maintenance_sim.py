"""무작위 유지보수 포인트: 설정대로 열화 발생 → 라벨(fault_injection_event) 기록 → 정비 완료 시 해소.
모두 시뮬레이션 검증입니다."""

import numpy as np
from sqlalchemy import select

from factory_app.maintenance_sim import DEFAULTS, MaintenanceScheduler
from factory_common.db import session_factory
from factory_common.models import FaultInjectionEvent
from tests.conftest import Plant
from tests.test_line_e2e import start_line


def test_scheduler_is_reproducible_and_respects_weights() -> None:
    conf = {**DEFAULTS, "enabled": True, "types": {"bearing": 1.0, "belt": 0.0}}
    a = MaintenanceScheduler(conf={**conf, "types": {"bearing": 1.0}}, inject=lambda p: 1,
                             rng=np.random.default_rng(3))
    plans = [a.plan() for _ in range(20)]
    assert {p.fault_type for p in plans} == {"bearing"}
    assert all(0.4 <= p.severity <= 0.9 and 600 <= p.ramp_s <= 2400 for p in plans)
    b = MaintenanceScheduler(conf={**conf, "types": {"bearing": 1.0}}, inject=lambda p: 1,
                             rng=np.random.default_rng(3))
    assert [b.plan() for _ in range(20)] == plans


def test_random_maintenance_point_ramps_and_is_resolved_by_maintenance(plant: Plant) -> None:
    p = plant
    rt = p.runtime
    rt.cells[1].maintenance = MaintenanceScheduler(
        conf={**DEFAULTS, "enabled": True, "first_after_min": 0.2, "mean_interval_min": 0.5,
              "min_gap_min": 0.2, "max_severity": [0.8, 0.8], "ramp_min": [1.0, 1.0],
              "types": {"pad_contamination": 1.0}},
        inject=lambda point: rt._inject_planned(1, point), rng=np.random.default_rng(1))
    start_line(p)
    p.runtime.advance(20)
    faults = p.client.get("/sim/faults").json()
    assert len(faults) == 1
    f = faults[0]
    assert f["source"] == "scheduled" and f["equipment_code"] == "DELTA-01"
    assert f["ramp_s"] == 60.0 and f["ended_at"] is None
    sev1 = rt.sim.severities()["pad_contamination"]
    p.runtime.advance(30)
    sev2 = rt.sim.severities()["pad_contamination"]
    assert 0.05 <= sev1 < sev2 < 0.8  # 서서히 나빠짐
    plan = p.client.get("/sim/maintenance-plan").json()
    assert plan["enabled"] and plan["active_fault_ids"] == [f["id"]]

    # 진행 중 열화가 있으면 다음 포인트는 만들지 않음(max_active 1)
    p.runtime.advance(40)
    assert len(p.client.get("/sim/faults").json()) == 1

    # 정비 오더 완료 → 열화 해소, 라벨에 정비 오더 연결
    mo = p.client.post("/api/mes/maintenance", json={
        "equipment_code": "DELTA-01", "description": "흡착 패드 교체"}).json()
    assert p.client.post(f"/api/mes/maintenance/{mo['id']}/close").status_code == 200
    p.runtime.advance(6)
    assert rt.sim.severities()["pad_contamination"] == 0.0
    with session_factory()() as db:
        ev = db.scalars(select(FaultInjectionEvent)).one()
        assert ev.ended_at is not None and ev.resolved_by_mo_id == mo["id"]
    assert p.client.get("/sim/maintenance-plan").json()["active_fault_ids"] == []


def test_llm_advice_rules_provider_and_context(plant: Plant, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """기본 제공자(rules): 외부 호출 없이 권고 생성 · 기록. 컨텍스트에 학습 라벨은 없다."""
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    p = plant
    assert p.client.get("/api/pdm/llm/status").json()["provider"] == "rules"
    start_line(p)
    p.runtime.advance(12)
    ctx = p.client.get("/api/pdm/llm/context", params={"equipment_code": "CONV-01"}).json()
    assert ctx["equipment"]["code"] == "CONV-01" and ctx["features_latest"]
    assert "fault_injection" not in str(ctx).lower()
    r = p.client.post("/api/pdm/llm/advice", json={"equipment_code": "CONV-01"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "OK" and body["advice"]["recommended_actions"]
    assert "알람이 없습니다" in body["advice"]["summary"]  # 알람이 없으면 원인을 지어내지 않음
    assert p.client.get("/api/pdm/llm/advice").json()[0]["id"] == body["id"]


def test_anthropic_provider_reports_errors_without_key(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """키 없이 anthropic 을 골라도 예외 대신 ERROR 결과(대체 권고는 generate_advice 가 채움)."""
    from factory_ai.llm import AnthropicAdvisor, advisor_from_env

    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")  # 외부로 나가지 않게
    adv = advisor_from_env()
    assert isinstance(adv, AnthropicAdvisor) and adv.model == "claude-opus-5-5"
    adv.timeout_s = 2.0
    res = adv.advise({"equipment": {"code": "CONV-01"}}, "test")
    assert res.status == "ERROR" and res.advice is None
