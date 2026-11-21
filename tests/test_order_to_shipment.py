"""1단계 완료 기준: 주문 → 작업오더 → 실적 → 출고 → ERP 재고 반영 (API 수준 e2e)."""

from typing import Any

import httpx
import pytest
from sqlalchemy import func, select

from factory_common.db import session_factory
from factory_common.models import AuditLog
from tests.conftest import Stack

ACTOR = {"X-Actor": "tester"}


def stock(stack: Stack) -> dict[str, int]:
    return {r["item_code"]: r["qty_on_hand"] for r in stack.erp.get("/api/erp/inventory").json()}


def released_work_order(stack: Stack, qty: int = 10) -> tuple[dict, dict, dict]:
    """수주 → 생산계획 → MES 전송 → 작업 시작까지 진행하고 (수주, 계획, 작업오더)를 돌려줍니다."""
    order = stack.erp.post(
        "/api/erp/orders",
        json={"customer_code": "C-001", "lines": [{"item_code": "FG-BOX4-WHT", "qty": qty}]},
        headers=ACTOR,
    )
    assert order.status_code == 201, order.text
    line_id = order.json()["lines"][0]["id"]

    plan = stack.erp.post("/api/erp/plans", json={"sales_order_line_id": line_id}, headers=ACTOR)
    assert plan.status_code == 201, plan.text
    assert plan.json()["planned_qty"] == qty

    released = stack.erp.post(f"/api/erp/plans/{plan.json()['id']}/release", headers=ACTOR)
    assert released.status_code == 200, released.text
    wo_no = released.json()["work_order_no"]

    wo = next(w for w in stack.mes.get("/api/mes/work-orders").json() if w["wo_no"] == wo_no)
    started = stack.mes.post(f"/api/mes/work-orders/{wo['id']}/start", headers=ACTOR)
    assert started.json()["status"] == "RUNNING"
    return order.json(), released.json(), started.json()


@pytest.mark.e2e
def test_order_to_shipment_flow(seeded: Stack) -> None:
    s = seeded
    before = stock(s)
    order, plan, wo = released_work_order(s, qty=10)

    assert plan["status"] == "RELEASED"
    assert wo["plan_no"] == plan["plan_no"] and wo["target_qty"] == 10
    assert s.erp.get(f"/api/erp/orders/{order['id']}").json()["status"] == "IN_PRODUCTION"

    # 적재함 2개(각 박스 5개) 실적 → 두 번째에서 작업오더 완료
    lots = []
    for crate in (1, 2):
        res = s.mes.post(
            "/api/mes/results",
            json={
                "work_order_no": wo["wo_no"],
                "good_qty": 5,
                "child_lots": [
                    {"lot_no": f"BX-{crate}-{i}", "lot_type": "BOX", "qty": 4} for i in range(5)
                ],
            },
            headers=ACTOR,
        )
        assert res.status_code == 201, res.text
        assert res.json()["erp_synced"] is True
        lots.append(res.json()["lot_no"])
    assert res.json()["work_order_status"] == "COMPLETED"

    # ERP: 완제품 입고 + BOM 백플러시 + 계획 완료
    mid = stock(s)
    assert mid["FG-BOX4-WHT"] == before.get("FG-BOX4-WHT", 0) + 10
    assert mid["WP-RECT-WHT"] == before["WP-RECT-WHT"] - 40
    assert mid["PK-BOX"] == before["PK-BOX"] - 10
    done_plan = next(p for p in s.erp.get("/api/erp/plans").json() if p["id"] == plan["id"])
    assert done_plan["status"] == "COMPLETED" and done_plan["produced_qty"] == 10

    # LOT 추적: 적재함 → 박스 5개, 박스 → 상위 적재함
    trace = s.mes.get(f"/api/mes/lots/{lots[0]}/trace").json()
    assert trace["lot"]["lot_type"] == "CRATE" and len(trace["lot"]["children"]) == 5
    up = s.mes.get("/api/mes/lots/BX-1-0/trace").json()
    assert [a["lot_no"] for a in up["ancestors"]] == [lots[0]]

    # 출고: 부분 출고 → 전량 출고
    line_id = order["lines"][0]["id"]
    for qty, lot_no, expected in ((5, lots[0], "PARTIALLY_SHIPPED"), (5, lots[1], "SHIPPED")):
        sh = s.erp.post(
            "/api/erp/shipments",
            json={
                "sales_order_id": order["id"],
                "lines": [{"sales_order_line_id": line_id, "qty": qty, "lot_no": lot_no}],
            },
            headers=ACTOR,
        )
        assert sh.status_code == 201, sh.text
        confirmed = s.erp.post(f"/api/erp/shipments/{sh.json()['id']}/confirm", headers=ACTOR)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == "CONFIRMED"
        assert s.erp.get(f"/api/erp/orders/{order['id']}").json()["status"] == expected

    assert stock(s)["FG-BOX4-WHT"] == before.get("FG-BOX4-WHT", 0)
    txn_types = {t["txn_type"] for t in s.erp.get("/api/erp/inventory/txns").json()}
    assert {"RECEIPT", "ISSUE", "SHIPMENT"} <= txn_types

    # 변경 API 는 요청자와 함께 감사 로그에 남습니다.
    with session_factory()() as db:
        n = db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.actor == "tester"))
    assert n is not None and n >= 10


def test_release_is_idempotent_on_mes_side(seeded: Stack) -> None:
    _, plan, wo = released_work_order(seeded)
    again = seeded.mes.post(
        "/api/mes/work-orders",
        json={"plan_no": plan["plan_no"], "item_code": "FG-BOX4-WHT", "target_qty": 10},
    )
    assert again.status_code == 200 and again.json()["wo_no"] == wo["wo_no"]
    assert len(seeded.mes.get("/api/mes/work-orders").json()) == 1
    # 이미 전송된 계획은 다시 전송할 수 없습니다.
    assert seeded.erp.post(f"/api/erp/plans/{plan['id']}/release").status_code == 409


def test_result_requires_running_work_order(seeded: Stack) -> None:
    wo = seeded.mes.post(
        "/api/mes/work-orders", json={"item_code": "FG-BOX4-WHT", "target_qty": 5}
    ).json()
    assert wo["status"] == "WAITING"
    res = seeded.mes.post("/api/mes/results", json={"work_order_no": wo["wo_no"], "good_qty": 5})
    assert res.status_code == 409


def test_erp_outage_then_resync_without_double_counting(seeded: Stack) -> None:
    s = seeded
    before = stock(s)
    _, _, wo = released_work_order(s)

    real_erp = s.mes_app.state.peer
    s.mes_app.state.peer = httpx.Client(
        base_url="http://erp.invalid",
        transport=httpx.MockTransport(lambda request: httpx.Response(503)),
    )
    res = s.mes.post(
        "/api/mes/results",
        json={"work_order_no": wo["wo_no"], "good_qty": 4, "defect_qty": 1, "defect_code": "DENT"},
    )
    assert res.status_code == 201 and res.json()["erp_synced"] is False
    assert stock(s).get("FG-BOX4-WHT", 0) == before.get("FG-BOX4-WHT", 0)  # ERP 미반영
    assert [r["id"] for r in s.mes.get("/api/mes/results?erp_synced=false").json()] == [
        res.json()["id"]
    ]

    s.mes_app.state.peer = real_erp
    for _ in range(2):  # 재전송을 반복해도 한 번만 반영
        synced = s.mes.post(f"/api/mes/results/{res.json()['id']}/sync")
        assert synced.json()["erp_synced"] is True
    assert stock(s)["FG-BOX4-WHT"] == before.get("FG-BOX4-WHT", 0) + 4

    # ERP 입고 API 자체도 같은 LOT 재요청을 중복 처리하지 않습니다.
    dup = s.erp.post(
        "/api/erp/inventory/production-receipts",
        json={
            "item_code": "FG-BOX4-WHT", "qty": 4, "lot_no": res.json()["lot_no"],
            "work_order_no": wo["wo_no"],
        },
    )
    assert dup.json()["duplicate"] is True
    assert stock(s)["FG-BOX4-WHT"] == before.get("FG-BOX4-WHT", 0) + 4

    quality = s.mes.get("/api/mes/quality").json()
    assert quality[0]["defect_code"] == "DENT" and quality[0]["qty"] == 1


def test_shipment_guards(seeded: Stack) -> None:
    s = seeded
    order, _, wo = released_work_order(s, qty=10)
    line_id = order["lines"][0]["id"]

    def ship(qty: int) -> Any:
        return s.erp.post(
            "/api/erp/shipments",
            json={
                "sales_order_id": order["id"],
                "lines": [{"sales_order_line_id": line_id, "qty": qty}],
            },
        )

    assert ship(11).status_code == 409  # 수주 잔량 초과

    pending = ship(5)
    assert pending.status_code == 201
    no_stock = s.erp.post(f"/api/erp/shipments/{pending.json()['id']}/confirm")
    assert no_stock.status_code == 409  # 완제품 재고 없음
    assert s.erp.get(f"/api/erp/orders/{order['id']}").json()["lines"][0]["shipped_qty"] == 0

    s.mes.post("/api/mes/results", json={"work_order_no": wo["wo_no"], "good_qty": 5})
    ok = s.erp.post(f"/api/erp/shipments/{pending.json()['id']}/confirm")
    assert ok.status_code == 200
    assert s.erp.post(f"/api/erp/shipments/{pending.json()['id']}/confirm").status_code == 409


def test_equipment_alarm_maintenance(seeded: Stack) -> None:
    s = seeded
    codes = {e["code"] for e in s.mes.get("/api/mes/equipment").json()}
    assert codes >= {"LINE-01", "CONV-01", "DELTA-01", "UR3-01", "AIR-01"}

    eq = s.mes.post("/api/mes/equipment/CONV-01/state", json={"state": "RUNNING"}).json()
    assert eq["state"] == "RUNNING"

    alarm = s.mes.post(
        "/api/mes/alarms",
        json={"equipment_code": "CONV-01", "code": "VIB_HIGH", "severity": "WARNING",
              "message": "진동 RMS 상승"},
    ).json()
    assert len(s.mes.get("/api/mes/alarms?active=true").json()) == 1
    assert s.mes.post(f"/api/mes/alarms/{alarm['id']}/clear").json()["cleared_at"] is not None
    assert s.mes.get("/api/mes/alarms?active=true").json() == []

    mo = s.mes.post(
        "/api/mes/maintenance",
        json={"equipment_code": "CONV-01", "description": "베어링 점검", "source": "PDM_ALERT"},
    ).json()
    assert mo["status"] == "OPEN" and mo["mo_no"].startswith("MO-")
    assert s.mes.post(f"/api/mes/maintenance/{mo['id']}/close").json()["status"] == "CLOSED"


def test_validation_and_duplicates(seeded: Stack) -> None:
    s = seeded
    dup = {"code": "WP-RECT-WHT", "name": "중복", "item_type": "RAW"}
    assert s.erp.post("/api/erp/items", json=dup).status_code == 409
    assert s.erp.post(
        "/api/erp/orders",
        json={"customer_code": "NOPE", "lines": [{"item_code": "FG-BOX4-WHT", "qty": 1}]},
    ).status_code == 404
    assert s.erp.post(
        "/api/erp/orders", json={"customer_code": "C-001", "lines": []}
    ).status_code == 422
    assert s.erp.post(
        "/api/erp/inventory/adjustments", json={"item_code": "PK-BOX", "qty": -99999}
    ).status_code == 409
    boms = s.erp.get("/api/erp/boms?parent_code=FG-BOX4-WHT").json()
    assert {(b["component_code"], b["qty_per"]) for b in boms} == {("WP-RECT-WHT", 4), ("PK-BOX", 1)}
