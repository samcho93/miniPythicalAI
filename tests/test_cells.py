"""설비(셀) 1~4대 · 색상 제품 — 시뮬레이션 검증."""

import pytest

from factory_common.cells import (
    COLORS,
    cell_config,
    color_of_item,
    eq_code,
    equipment_label,
    parse_code,
    product_code,
)
from factory_common.lineconfig import load_line_config
from tests.conftest import Plant


def test_equipment_codes_and_cell_config() -> None:
    assert eq_code("CONV", 2) == "CONV-02" and eq_code("CAMA", 3) == "CAM-A-03"
    assert parse_code("CAM-B-04") == ("CAMB", 4) and parse_code("LINE-01") == ("LINE", 1)
    assert parse_code("CAM-A") is None and parse_code("FOO-01") is None
    assert equipment_label("DELTA-02") == "델타 로봇 #2"
    cfg = cell_config(load_line_config(), 3)
    assert cfg.line_id == "line3" and cfg["conveyor"]["equipment_code"] == "CONV-03"
    assert cfg["camera_b"]["equipment_code"] == "CAM-B-03" and cfg["equipment"]["AIR"] == "AIR-03"
    assert load_line_config()["conveyor"]["equipment_code"] == "CONV-01"  # 원본은 그대로
    assert color_of_item(product_code("RED")) == "RED" and color_of_item("PK-BOX") is None
    assert len(COLORS) == 5


def _start_all(p: Plant) -> None:
    p.runtime.advance(0.5)
    r = p.client.post("/api/line/commands", json={"command": "start", "confirm": True, "cell": 0})
    assert r.status_code == 202, r.text
    assert r.json()["cells"] == sorted(p.runtime.cells)


@pytest.mark.e2e
def test_each_cell_produces_its_assigned_color(plant: Plant) -> None:
    p = plant
    assert p.runtime.cell_count == 2  # line.yaml cells.default_count
    for color, cell in (("RED", 1), ("BLU", 2)):
        r = p.client.post("/api/mes/work-orders", json={
            "item_code": product_code(color), "target_qty": 5, "cell_no": cell})
        assert r.status_code == 201, r.text
    _start_all(p)
    p.runtime.advance(75)

    factory = p.client.get("/api/line/factory").json()
    assert factory["cell_count"] == 2 and [c["cell_no"] for c in factory["cells"]] == [1, 2]
    by_cell = {c["cell_no"]: c for c in factory["cells"]}
    assert by_cell[1]["product"]["color"] == "RED" and by_cell[2]["product"]["color"] == "BLU"
    assert all(w["color"] == "BLU" for w in by_cell[2]["workpieces"])
    for c in by_cell.values():
        assert c["line"]["counters"]["crates_shipped"] >= 1, c["line"]["counters"]

    wos = {w["item_code"]: w for w in p.client.get("/api/mes/work-orders").json()}
    red, blu = wos[product_code("RED")], wos[product_code("BLU")]
    assert red["cell_no"] == 1 and blu["cell_no"] == 2
    assert red["good_qty"] == 5 and blu["good_qty"] == 5  # 적재함 1개 = 박스 5개
    # 센서 · 설비 코드는 셀별
    codes = {s["equipment_code"] for s in p.client.get("/api/line/sensors").json()}
    assert {"CONV-01", "CONV-02", "DELTA-02", "AIR-02", "UR3-02"} <= codes
    lots = p.client.get("/api/mes/lots", params={"lot_type": "WORKPIECE"}).json()
    assert any(lot["item_id"] for lot in lots)


@pytest.mark.e2e
def test_cell_count_change_and_per_cell_fault(plant: Plant) -> None:
    p = plant
    hdr = {"X-Actor": "tester"}
    r = p.client.put("/api/line/cells", json={"count": 3, "confirm": True}, headers=hdr)
    assert r.status_code == 200, r.text
    assert [c["active"] for c in r.json()] == [True, True, True, False]
    assert p.runtime.cell_count == 3
    _start_all(p)
    p.runtime.advance(3)
    assert p.client.get("/api/line/state", params={"cell": 3}).json()["line"]["state"] == "RUNNING"

    # 운전 중인 설비는 끌 수 없음 → 정지 후 줄이기
    r = p.client.put("/api/line/cells", json={"count": 1, "confirm": True}, headers=hdr)
    assert r.status_code == 409
    p.client.post("/api/line/commands", json={"command": "stop", "confirm": True, "cell": 3})
    p.client.post("/api/line/commands", json={"command": "stop", "confirm": True, "cell": 2})
    p.runtime.advance(1)
    r = p.client.put("/api/line/cells", json={"count": 2, "confirm": True}, headers=hdr)
    assert r.status_code == 200 and p.runtime.cell_count == 2
    assert p.client.get("/api/line/state", params={"cell": 3}).status_code == 404

    # 고장은 지정한 설비에만
    r = p.client.post("/sim/faults", json={"fault_type": "bearing", "severity": 0.8, "cell": 2})
    assert r.status_code == 201 and r.json()["equipment_code"] == "CONV-02"
    assert p.runtime.cell(2).sim.faults and not p.runtime.cell(1).sim.faults


@pytest.mark.e2e
def test_cell_follows_work_orders(plant: Plant) -> None:
    """계획 따라 운전: 작업지시가 시작되면 설비가 스스로 기동하고, 마지막 작업지시를 끝내면 정지(대기)."""
    p = plant
    p.runtime.advance(0.5)
    p.client.post("/api/line/commands", json={"command": "stop", "confirm": True, "cell": 0})
    p.runtime.advance(0.5)
    state = lambda n: p.client.get("/api/line/state", params={"cell": n}).json()  # noqa: E731
    assert state(2)["line"]["state"] in ("IDLE", "READY")
    p.client.post("/api/mes/work-orders", json={
        "item_code": product_code("GRN"), "target_qty": 5, "cell_no": 2})
    p.runtime.advance(3)
    s2 = state(2)
    assert s2["line"]["state"] == "RUNNING" and s2["product"]["color"] == "GRN"
    assert state(1)["line"]["state"] in ("IDLE", "READY")  # 작업지시 없는 설비는 그대로 대기
    p.runtime.advance(80)
    wo = p.client.get("/api/mes/work-orders", params={"cell_no": 2}).json()[0]
    assert wo["status"] == "COMPLETED"
    p.runtime.advance(4)
    assert state(2)["line"]["state"] in ("IDLE", "READY")
    events = [e["message"] for e in p.client.get("/api/line/events", params={"cell": 2}).json()]
    assert any("작업지시를 모두 마쳐" in m for m in events)


def test_no_autostart_cells_wait_for_plan(plant: Plant, monkeypatch: pytest.MonkeyPatch) -> None:
    """자동 기동 끔(run.bat 기본): 처음엔 모두 대기, 작업지시가 시작된 설비만 기동."""
    from factory_app.runtime import Runtime

    p = plant
    monkeypatch.setattr(p.runtime.settings, "sim_autostart", False)
    rt = Runtime(p.client, store=p.runtime.store,  # type: ignore[arg-type]
                 origin=p.runtime.origin)
    p.app.state.runtime = rt
    try:
        rt.advance(2)
        state = lambda n: p.client.get("/api/line/state", params={"cell": n}).json()  # noqa: E731
        assert all(state(n)["line"]["state"] in ("IDLE", "READY") for n in rt.cells)
        p.client.post("/api/mes/work-orders", json={
            "item_code": product_code("YEL"), "target_qty": 5, "cell_no": 1})
        rt.advance(3)
        assert state(1)["line"]["state"] == "RUNNING" and state(1)["product"]["color"] == "YEL"
        assert state(2)["line"]["state"] in ("IDLE", "READY")  # 작업지시 없는 설비는 대기
    finally:
        rt.bus.close()
