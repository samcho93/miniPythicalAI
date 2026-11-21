"""3단계 완료 기준: 시뮬레이터 라인 시퀀스 e2e (공급 → 박스 4개 → UR 적재 → 만재 출고 자동 반복)
+ 주문→생산→출고→ERP 반영 전체 흐름. 모두 시뮬레이션 검증입니다."""

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from factory_common.db import session_factory
from factory_common.models import (
    AuditLog,
    PlcTagLog,
    RobotState,
    SensorReading,
    VibrationWindow,
    VisionDetection,
    VisionPdmEvent,
)
from tests.conftest import ROOT, Plant


def release_demo_order(p: Plant) -> dict:
    order = next(o for o in p.client.get("/api/erp/orders").json()
                 if o["order_no"] == "SO-DEMO-001")
    plan = p.client.post("/api/erp/plans",
                         json={"sales_order_line_id": order["lines"][0]["id"]}).json()
    released = p.client.post(f"/api/erp/plans/{plan['id']}/release")
    assert released.status_code == 200, released.text
    return order


def start_line(p: Plant) -> None:
    p.runtime.advance(0.5)
    r = p.client.post("/api/line/commands", json={"command": "start", "confirm": True})
    assert r.status_code == 202, r.text
    p.runtime.advance(0.2)
    assert p.client.get("/api/line/state").json()["line"]["state"] == "RUNNING"


@pytest.mark.e2e
def test_order_to_shipment_through_simulated_line(plant: Plant) -> None:
    p = plant
    order = release_demo_order(p)
    start_line(p)
    p.runtime.advance(130)

    snap = p.client.get("/api/line/state").json()
    c = snap["line"]["counters"]
    assert c["crates_shipped"] >= 2, c
    assert c["good"] >= 40 and c["infeed"] >= c["good"]

    # MES: 작업오더 완료, 실적 2건(적재함 = 박스 5개)
    wos = p.client.get("/api/mes/work-orders").json()
    assert wos[0]["status"] == "COMPLETED" and wos[0]["good_qty"] == 10
    results = p.client.get("/api/mes/results").json()
    assert len(results) >= 2 and all(r["erp_synced"] for r in results)

    # LOT 추적: 공작물 → 박스 → 적재함
    crate_lot = results[-1]["lot_no"]
    trace = p.client.get(f"/api/mes/lots/{crate_lot}/trace").json()["lot"]
    assert trace["lot_type"] == "CRATE" and len(trace["children"]) == 5
    box = trace["children"][0]
    assert box["lot_type"] == "BOX" and len(box["children"]) == 4
    wp = box["children"][0]["lot_no"]
    up = p.client.get(f"/api/mes/lots/{wp}/trace").json()["ancestors"]
    assert [a["lot_type"] for a in up] == ["BOX", "CRATE"]

    # ERP: 출고 확정·수주 완료·재고 반영 (출고 라인에 적재함 LOT 기록)
    shipments = p.client.get("/api/erp/shipments").json()
    assert {s["status"] for s in shipments} == {"CONFIRMED"}
    assert {s["lines"][0]["lot_no"] for s in shipments} >= {crate_lot}
    assert p.client.get(f"/api/erp/orders/{order['id']}").json()["status"] == "SHIPPED"
    stock = {i["item_code"]: i["qty_on_hand"] for i in p.client.get("/api/erp/inventory").json()}
    assert stock["FG-BOX4-WHT"] == 0 and stock["WP-RECT-WHT"] == 1200 - 40

    # 시계열 저장
    with session_factory()() as db:
        for model in (SensorReading, VibrationWindow, VisionDetection, RobotState, PlcTagLog,
                      VisionPdmEvent):
            assert (db.scalar(select(func.count()).select_from(model)) or 0) > 0, model

    # 대시보드·OEE
    dash = p.client.get("/api/dashboard/summary").json()
    assert dash["line"]["state"] == "RUNNING"
    assert dash["kpi"]["availability"] > 0.95 and dash["kpi"]["oee"] > 0.3
    assert dash["logistics"]["shipments_confirmed"] == len(shipments)
    assert sum(h["good"] for h in dash["hourly"]) >= 10
    events = {e["type"] for e in p.client.get("/api/line/events?limit=300").json()}
    assert {"BOX_FULL", "BOX_LOADED", "CRATE_SHIPPED"} <= events


def test_line_keeps_running_without_work_order(plant: Plant) -> None:
    """작업오더가 없으면 실적은 보류되고 라인은 계속 돈다. 오더가 생기면 보류분이 반영된다."""
    p = plant
    start_line(p)
    p.runtime.advance(100)
    assert p.client.get("/api/line/state").json()["line"]["counters"]["crates_shipped"] >= 1
    assert p.client.get("/api/mes/results").json() == []
    assert p.runtime.mes.pending
    release_demo_order(p)
    p.runtime.advance(1)
    assert len(p.client.get("/api/mes/results").json()) >= 1


def test_command_guards_and_audit(plant: Plant) -> None:
    p = plant
    p.runtime.advance(0.5)
    no_confirm = p.client.post("/api/line/commands", json={"command": "start"})
    assert no_confirm.status_code == 400
    no_actor = p.client.post("/api/line/commands", json={"command": "start", "confirm": True},
                             headers={"X-Actor": ""})
    assert no_actor.status_code == 401
    bad = p.client.post("/api/line/commands", json={"command": "jog", "confirm": True})
    assert bad.status_code == 422  # 조깅 등 허용 목록 밖 명령은 없음
    with session_factory()() as db:
        denied = db.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "line.command.denied"))
    assert denied == 2


def test_safety_inputs_stop_line_and_reset(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(5)
    p.client.post("/sim/io", json={"signal": "estop", "value": False})
    p.runtime.advance(0.5)
    snap = p.client.get("/api/line/state").json()
    assert snap["line"]["state"] == "ERROR" and snap["line"]["error_text"] == "비상정지"
    assert snap["line"]["lamps"]["red"] and not snap["conveyor"]["running"]
    assert snap["ur"]["safety"] == "EMERGENCY_STOP"
    # 비상정지가 눌린 동안에는 리셋해도 복귀하지 않음 (웹은 안전을 해제할 수 없음)
    p.client.post("/api/line/commands", json={"command": "reset", "confirm": True})
    p.runtime.advance(0.5)
    assert p.client.get("/api/line/state").json()["line"]["state"] == "ERROR"
    alarms = p.client.get("/api/mes/alarms?active=true").json()
    assert alarms and alarms[0]["severity"] == "CRITICAL"
    # 해제 → 리셋 → READY → 기동
    p.client.post("/sim/io", json={"signal": "estop", "value": True})
    p.runtime.advance(0.2)
    p.client.post("/api/line/commands", json={"command": "reset", "confirm": True})
    p.runtime.advance(0.5)
    assert p.client.get("/api/line/state").json()["line"]["state"] == "READY"
    assert p.client.get("/api/mes/alarms?active=true").json() == []
    p.client.post("/api/line/commands", json={"command": "start", "confirm": True})
    p.runtime.advance(30)
    assert p.client.get("/api/line/state").json()["line"]["counters"]["good"] > 10


def test_pause_resume(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(10)
    p.client.post("/api/line/commands", json={"command": "pause", "confirm": True})
    p.runtime.advance(3)
    before = p.client.get("/api/line/state").json()
    assert before["line"]["state"] == "PAUSED" and not before["conveyor"]["running"]
    p.runtime.advance(5)
    assert p.client.get("/api/line/state").json()["conveyor"]["encoder"] == \
        before["conveyor"]["encoder"]
    p.client.post("/api/line/commands", json={"command": "resume", "confirm": True})
    p.runtime.advance(5)
    assert p.client.get("/api/line/state").json()["line"]["state"] == "RUNNING"


def test_snapshot_matches_contract_sample(plant: Plant) -> None:
    p = plant
    start_line(p)
    p.runtime.advance(15)
    snap = p.client.get("/api/line/state").json()
    sample = json.loads(Path(ROOT / "docs/samples/line_snapshot.json").read_text("utf-8"))

    def keys(d: dict, prefix: str = "") -> set[str]:
        out = set()
        for k, v in d.items():
            out.add(prefix + k)
            if isinstance(v, dict) and k not in ("equipment_levels",):
                out |= keys(v, prefix + k + ".")
        return out

    assert keys(sample) <= keys(snap)
    assert len(snap["ur"]["joints"]) == 6
    assert snap["workpieces"], "벨트 위 추적 중인 공작물이 있어야 합니다"
    metrics = {(s["equipment_code"], s["metric"]) for s in snap["sensors"]}
    assert ("CONV-01", "vib_rms") in metrics and ("AIR-01", "pressure") in metrics
    cams = p.client.get("/api/line/cameras").json()
    assert {c["id"] for c in cams} == {"a", "b"}
    jpg = p.client.get("/api/line/cameras/a/snapshot")
    assert jpg.status_code == 200 and jpg.content[:2] == b"\xff\xd8"


def test_websocket_pushes_snapshots(plant: Plant) -> None:
    p = plant
    p.runtime.advance(0.5)
    with p.client.websocket_connect("/api/line/ws?hz=20") as ws:
        first = json.loads(ws.receive_text())
        p.runtime.advance(0.5)
        second = json.loads(ws.receive_text())
    assert first["line_id"] == "line1" and second["seq"] >= first["seq"]
