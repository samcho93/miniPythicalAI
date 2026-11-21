"""예지보전 DB 탐색 · 무작위(블라인드) 고장 · 자동 학습 — 시뮬레이션 검증."""

from sqlalchemy import select

from factory_common.db import session_factory
from factory_common.models import FaultInjectionEvent, ModelRegistry
from tests.test_line_e2e import Plant, start_line


def test_random_blind_fault_is_hidden_until_reveal(plant: Plant) -> None:
    p = plant
    start_line(p)
    r = p.client.post("/sim/faults/random", json={"cell": 2, "target": "DELTA",
                                                  "window_s": [1, 3]})
    assert r.status_code == 202, r.text
    assert r.json()["blind"] and r.json()["cell"] == 2
    assert p.client.get("/sim/faults/pending").json()["count"] == 1
    p.runtime.advance(5)
    assert p.client.get("/sim/faults/pending").json()["count"] == 0

    faults = p.client.get("/sim/faults").json()
    f = next(x for x in faults if x["source"] == "random")
    assert f["equipment_code"] == "DELTA-02" and f["blind"]
    assert f["fault_type"] is None and f["severity"] is None  # 블라인드: 내용 숨김

    shown = p.client.post(f"/sim/faults/{f['id']}/reveal").json()
    assert shown["fault_type"] in ("vacuum_leak", "pad_contamination") and shown["severity"] > 0
    with session_factory()() as db:
        ev = db.get(FaultInjectionEvent, f["id"])
        assert ev is not None and not ev.blind


def test_random_fault_choices_are_not_predictable(plant: Plant) -> None:
    """시드 고정(SIM_SEED=7)이어도 무작위 고장은 시드 없는 난수 — 같은 요청이 같은 결과가 아님."""
    rt = plant.runtime
    picks = {(pf.cell, pf.fault_type, pf.severity, round(pf.due_clock, 3))
             for pf in (rt.schedule_random_fault(window_s=(10, 600)) for _ in range(12))}
    assert len(picks) >= 10
    bad = plant.client.post("/sim/faults/random", json={"window_s": [50, 10]})
    assert bad.status_code == 422


def test_pdm_explorer_and_auto_train(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(120)

    tables = {t["table"]: t for t in p.client.get("/api/pdm/db/tables").json()}
    assert tables["feature_window"]["rows"] > 0 and tables["sensor_reading"]["rows"] > 0
    assert tables["feature_window"]["stage"] == "특징"
    rows = p.client.get("/api/pdm/db/feature_window",
                        params={"equipment_code": "CONV-02", "limit": 5}).json()
    assert len(rows["rows"]) == 5 and all(r["equipment_code"] == "CONV-02" for r in rows["rows"])
    assert p.client.get("/api/pdm/db/nope").status_code == 404

    ov = p.client.get("/api/pdm/overview", params={"days": 1}).json()
    assert {"CONV-01", "DELTA-02"} <= set(ov["equipment"])
    day = next(d for d in ov["days"] if d["equipment_code"] == "CONV-01")
    assert day["windows"] > 0 and day["labels"].get("normal", 0) > 0

    csv = p.client.get("/api/pdm/export/features.csv", params={"equipment_code": "CONV-01"})
    assert csv.status_code == 200 and "attachment" in csv.headers["content-disposition"]
    header = csv.text.lstrip("﻿").splitlines()[0].split(",")
    assert header[:3] == ["ts_start", "ts_end", "equipment_code"] and header[-1] == "fault_event_id"
    assert "vib_rms" in header

    # 자동 학습: 정상 윈도우가 기준 이상 모이면 운영 모델이 스스로 등록
    from factory_ai.train import auto_bootstrap
    with session_factory()() as db:
        done = auto_bootstrap(db, p.runtime.store, p.runtime.now(), ["CONV-01", "CONV-02"],
                              min_normal=10)
        assert set(done) == {"CONV-01", "CONV-02"}
        prod = db.scalars(select(ModelRegistry).where(ModelRegistry.status == "PRODUCTION")).all()
        assert len([m for m in prod if m.kind == "anomaly"]) == 2
        # 이미 운영 모델이 있으면 다시 학습하지 않음
        assert auto_bootstrap(db, p.runtime.store, p.runtime.now(), ["CONV-01"],
                              min_normal=10) == []
