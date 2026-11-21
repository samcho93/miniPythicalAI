"""6·7단계 완료 기준(시뮬레이션 검증):
정상 운전 데이터 → feature_window 자동 적재 → 데이터셋·학습·레지스트리 →
고장 주입 → 추론 → pdm_alert → MES 정비 오더 → 대시보드·PLC 단계 신호."""

from sqlalchemy import func, select

from factory_common.db import session_factory
from factory_common.models import FaultInjectionEvent, FeatureWindow, InferenceResult
from tests.test_line_e2e import Plant, start_line


def test_fault_injection_to_alert_to_maintenance(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(240)  # 정상 운전 4분

    with session_factory()() as db:
        n_fw = db.scalar(select(func.count()).select_from(FeatureWindow)) or 0
    assert n_fw >= 80  # 5초 윈도우 × 2설비

    feats = p.client.get("/api/pdm/features?equipment_code=CONV-01&limit=5").json()
    assert feats[0]["label"] == "normal" and "vib_rms" in feats[0]["features"]
    assert feats[0]["cond"]["running_ratio"] > 0.5

    ds = p.client.post("/api/pdm/datasets", json={"name": "normal-4m", "minutes": 10})
    assert ds.status_code == 201, ds.text
    models = p.client.post("/api/pdm/models/train",
                           json={"dataset_version_id": ds.json()["id"]})
    assert models.status_code == 201, models.text
    anomaly = {m["equipment_code"]: m for m in models.json() if m["kind"] == "anomaly"}
    assert set(anomaly) == {"CONV-01", "DELTA-01", "CONV-02", "DELTA-02"}  # 설비 2대(기본)
    assert all(m["status"] == "PRODUCTION" for m in anomaly.values())
    assert anomaly["CONV-01"]["metrics"]["false_positive_rate"] <= 0.1

    p.runtime.advance(30)
    assert p.client.get("/api/pdm/alerts").json() == []  # 정상 구간 오탐 없음

    fault = p.client.post("/sim/faults", json={"fault_type": "bearing", "severity": 0.8})
    assert fault.status_code == 201 and fault.json()["equipment_code"] == "CONV-01"
    p.runtime.advance(60)

    alerts = p.client.get("/api/pdm/alerts").json()
    assert alerts and alerts[0]["equipment_code"] == "CONV-01", alerts
    assert alerts[0]["maintenance_order_no"], "정비 오더가 연결되어야 합니다"
    assert alerts[0]["evidence"][0]["feature"].startswith("vib_")
    mos = p.client.get("/api/mes/maintenance").json()
    assert mos[0]["source"] == "PDM_ALERT" and mos[0]["mo_no"] == alerts[0]["maintenance_order_no"]

    # 알람 → 정비 권고(기본 규칙 기반): 근거 특징에서 원인 · 조치, 안전 절차가 먼저
    adv = p.client.post("/api/pdm/llm/advice", json={"alert_id": alerts[0]["id"]}).json()
    assert adv["status"] == "OK" and adv["alert_id"] == alerts[0]["id"]
    assert adv["advice"]["recommended_actions"][0].startswith("에너지 차단")
    assert any("진동" in c for c in adv["advice"]["likely_causes"])
    ctx = p.client.get("/api/pdm/llm/context", params={"alert_id": alerts[0]["id"]}).json()
    assert ctx["alert"]["evidence"] and ctx["inference_recent"]

    snap = p.client.get("/api/line/state").json()
    assert snap["pdm"]["equipment_levels"]["CONV-01"] in ("WARNING", "CRITICAL")
    assert snap["line"]["state"] == "RUNNING"  # AI 는 권고만: 라인은 계속 운전
    assert snap["line"]["lamps"]["yellow"]  # PLC 에는 단계 신호만 전달
    dash = p.client.get("/api/dashboard/summary").json()
    assert dash["alerts"] and dash["alerts"][0]["maintenance_order_no"]
    conv = next(e for e in dash["equipment"] if e["code"] == "CONV-01")
    assert conv["pdm_level"] != "NORMAL" and conv["health"] < 0.8

    # 라벨 추적: 고장 구간 윈도우에 fault_injection_event 가 연결됨
    p.client.delete(f"/sim/faults/{fault.json()['id']}")
    p.runtime.advance(10)
    with session_factory()() as db:
        ev = db.scalar(select(FaultInjectionEvent))
        assert ev is not None and ev.ended_at is not None
        labeled = db.scalar(select(func.count()).select_from(FeatureWindow).where(
            FeatureWindow.fault_event_id == ev.id)) or 0
        scored = db.scalar(select(func.count()).select_from(InferenceResult)) or 0
    assert labeled >= 10 and scored > 0
    hist = p.client.get("/api/pdm/inference?equipment_code=CONV-01&minutes=60").json()
    assert max(h["anomaly_score"] for h in hist) >= 1.0
    health = {h["equipment_code"]: h for h in p.client.get("/api/pdm/health").json()}
    assert health["CONV-01"]["model"].startswith("anomaly-CONV-01")


def test_vacuum_leak_reduces_pick_success_and_alerts(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(200)
    ds = p.client.post("/api/pdm/datasets", json={"minutes": 10}).json()
    assert p.client.post("/api/pdm/models/train",
                         json={"dataset_version_id": ds["id"]}).status_code == 201
    p.client.post("/sim/faults", json={"fault_type": "vacuum_leak", "severity": 0.9})
    p.runtime.advance(90)
    alerts = p.client.get("/api/pdm/alerts").json()
    assert any(a["equipment_code"] == "DELTA-01" for a in alerts), alerts
    vac = next(s for s in p.client.get("/api/line/sensors").json()
               if s["equipment_code"] == "DELTA-01" and s["metric"] == "vacuum")
    assert vac["value"] > -50  # 진공도 저하(가정 모델)
