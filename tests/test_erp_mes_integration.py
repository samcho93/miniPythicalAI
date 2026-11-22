"""그룹 B: 생산계획서(불러오기 · 편집 · 배정 · 확정 · 생산 시작) · MRP · 구매 · 디스패치 ·
연동 그래프 — 시뮬레이션 검증."""

import pytest

from factory_common.cells import product_code
from tests.conftest import Plant

H = {"X-Actor": "planner"}


def test_schedule_example_edit_allocate_confirm_release(plant: Plant) -> None:
    c = plant.client
    ex = {e["key"]: e for e in c.get("/api/erp/schedules/examples").json()}
    assert {"single", "two_colors", "four_colors", "five_colors_rush", "big_single"} <= set(ex)
    sc = c.post("/api/erp/schedules/examples/two_colors", headers=H).json()
    assert sc["status"] == "DRAFT" and sc["source"] == "EXAMPLE" and len(sc["lines"]) == 2
    assert sc["allocation"]["cells_used"] == 2  # 색 2종 → 설비 2대

    # 편집 저장: 옐로 추가 → 설비 3대
    lines = [{"item_code": ln["item_code"], "qty": ln["qty"], "priority": ln["priority"],
              "due_date": ln["due_date"]} for ln in sc["lines"]]
    lines.append({"item_code": product_code("YEL"), "qty": 12, "priority": 4})
    r = c.put(f"/api/erp/schedules/{sc['id']}", headers=H, json={
        "name": "수정한 계획", "plan_date": sc["plan_date"], "shift_hours": 8, "lines": lines})
    assert r.status_code == 200, r.text
    sc = r.json()
    assert sc["name"] == "수정한 계획" and sc["allocation"]["cells_used"] == 3

    # 설비 1대 고정으로 다시 배정 → 품목 전환 포함
    sc = c.post(f"/api/erp/schedules/{sc['id']}/allocate", headers=H, json={"cell_count": 1}).json()
    jobs = sc["allocation"]["cells"][0]["jobs"]
    assert len(jobs) == 3 and sum(j["changeover_min"] for j in jobs) == 10
    # 자동으로 되돌리고 확정 → 생산 시작
    sc = c.post(f"/api/erp/schedules/{sc['id']}/allocate", headers=H, json={}).json()
    assert c.post(f"/api/erp/schedules/{sc['id']}/confirm", headers=H).json()["status"] == \
        "CONFIRMED"
    r = c.post(f"/api/erp/schedules/{sc['id']}/release", headers=H)
    assert r.status_code == 200, r.text
    sc = r.json()
    assert sc["status"] == "RELEASED" and all(ln["work_order_nos"] for ln in sc["lines"])

    wos = c.get("/api/mes/work-orders").json()
    assert {w["cell_no"] for w in wos} == {1, 2, 3}
    assert all(w["planned_start"] and w["planned_end"] and w["seq"] == 1 for w in wos)
    board = c.get("/api/mes/dispatch").json()
    assert [len(cell["queue"]) for cell in board["cells"]] == [1, 1, 1, 0]
    # 생산 시작한 계획은 고치거나 지울 수 없음
    assert c.put(f"/api/erp/schedules/{sc['id']}", headers=H, json={
        "name": "x", "lines": lines}).status_code == 409
    assert c.delete(f"/api/erp/schedules/{sc['id']}", headers=H).status_code == 409


def test_schedule_split_export_import_and_from_orders(plant: Plant) -> None:
    c = plant.client
    big = c.post("/api/erp/schedules/examples/big_single", headers=H).json()
    alloc = big["allocation"]
    assert alloc["cells_used"] >= 2 and all(j["parts"] > 1 for cell in alloc["cells"]
                                            for j in cell["jobs"])
    c.post(f"/api/erp/schedules/{big['id']}/release", headers=H)
    plan = c.get(f"/api/erp/schedules/{big['id']}").json()["lines"][0]
    assert len(plan["work_order_nos"]) == alloc["cells_used"]  # 분할 → 작업지시 여러 건

    exported = c.get(f"/api/erp/schedules/{big['id']}/export").json()
    assert exported["format"] == "minifactory.schedule.v1"
    again = c.post("/api/erp/schedules/import", headers=H, json=exported).json()
    assert again["source"] == "IMPORT" and again["status"] == "DRAFT"
    assert [ln["qty"] for ln in again["lines"]] == [ln["qty"] for ln in exported["lines"]]
    assert c.post("/api/erp/schedules/import", headers=H,
                  json={**exported, "format": "other"}).status_code == 422

    so = c.post("/api/erp/schedules/from-orders", headers=H, json={}).json()
    assert so["source"] == "ORDERS" and len(so["lines"]) == 5  # 시드 수주 3건 · 5라인
    assert all(ln["sales_order_line_id"] and ln["order_no"] for ln in so["lines"])
    assert so["allocation"]["cells_used"] == 4  # 색 5종 → 최대 4대


def test_mrp_purchase_receive_and_summary(plant: Plant) -> None:
    c = plant.client
    # 레드 400박스 계획 → 공작물 1600개 필요(재고 1200 + 안전재고 400)
    c.post("/api/erp/schedules", headers=H, json={
        "name": "대량", "lines": [{"item_code": product_code("RED"), "qty": 400}]})
    mrp = {r["item_code"]: r for r in c.get("/api/erp/mrp").json()["rows"]}
    red = mrp["WP-RECT-RED"]
    assert red["required"] == 1600 and red["on_hand"] == 1200 and red["shortage"] == 800
    assert red["suggested_qty"] == 800
    pos = c.post("/api/erp/purchase-orders/from-mrp", headers=H, json={}).json()
    po = next(p for p in pos if p["item_code"] == "WP-RECT-RED")
    assert po["supplier_code"] == "S-001" and po["source"] == "MRP"
    assert c.get("/api/erp/mrp").json()["rows"] and \
        {r["item_code"]: r for r in c.get("/api/erp/mrp").json()["rows"]}["WP-RECT-RED"][
            "shortage"] == 0  # 발주잔 반영
    r = c.post(f"/api/erp/purchase-orders/{po['id']}/receive", headers=H, json={"qty": 300})
    assert r.json()["status"] == "PARTIAL"
    r = c.post(f"/api/erp/purchase-orders/{po['id']}/receive", headers=H, json={})
    assert r.json()["status"] == "RECEIVED" and r.json()["received_qty"] == 800
    stock = {s["item_code"]: s["qty_on_hand"] for s in c.get("/api/erp/inventory").json()}
    assert stock["WP-RECT-RED"] == 2000
    s = c.get("/api/erp/summary").json()
    assert s["open_orders"] == 3 and s["backlog_boxes"] == 65 and s["stock_value"] > 0
    assert s["backlog_by_color"]["RED"] == 15
    # 완제품은 구매 불가
    assert c.post("/api/erp/purchase-orders", headers=H, json={
        "item_code": product_code("RED"), "qty": 10}).status_code == 422


def test_dispatch_reorder_export_import(plant: Plant) -> None:
    c = plant.client
    ids = [c.post("/api/mes/work-orders", json={"item_code": product_code(col), "target_qty": 5})
           .json()["id"] for col in ("RED", "BLU", "GRN")]
    board = c.get("/api/mes/dispatch").json()
    assert len(board["unassigned"]) == 3
    r = c.post("/api/mes/dispatch/reorder", headers=H,
               json={"cell_no": 2, "work_order_ids": [ids[2], ids[0]]})
    q2 = r.json()["cells"][1]["queue"]
    assert [w["id"] for w in q2] == [ids[2], ids[0]] and [w["seq"] for w in q2] == [1, 2]
    saved = c.get("/api/mes/dispatch/export").json()
    c.post("/api/mes/dispatch/reorder", headers=H, json={"cell_no": None,
                                                          "work_order_ids": ids})
    assert len(c.get("/api/mes/dispatch").json()["unassigned"]) == 3
    r = c.post("/api/mes/dispatch/import", headers=H, json=saved).json()
    assert r["applied"] == 3 and [w["id"] for w in r["cells"][1]["queue"]] == [ids[2], ids[0]]


@pytest.mark.e2e
def test_orders_to_schedule_to_cells_to_shipment(plant: Plant) -> None:
    """수주(2색) → 생산계획서 → 설비 2대 생산 → 실적 · LOT → ERP 출고 · 계획 완료 · 연동 그래프."""
    p, c = plant, plant.client
    so2 = next(o for o in c.get("/api/erp/orders").json() if o["order_no"] == "SO-DEMO-002")
    sc = c.post("/api/erp/schedules/from-orders", headers=H,
                json={"order_ids": [so2["id"]]}).json()
    assert {ln["qty"] for ln in sc["lines"]} == {15, 10}  # 레드 15 · 블루 10
    assert sc["allocation"]["cells_used"] == 2
    assert c.post(f"/api/erp/schedules/{sc['id']}/release", headers=H).status_code == 200
    p.runtime.advance(0.5)
    c.post("/api/line/commands", json={"command": "start", "confirm": True, "cell": 0})
    p.runtime.advance(200)

    order = next(o for o in c.get("/api/erp/orders").json() if o["order_no"] == "SO-DEMO-002")
    assert order["status"] == "SHIPPED", order
    sc = c.get(f"/api/erp/schedules/{sc['id']}").json()
    assert sc["status"] == "COMPLETED" and sc["produced_qty"] == 25
    snaps = {s["cell_no"]: s["product"]["color"] for s in
             c.get("/api/line/factory").json()["cells"]}
    assert set(snaps.values()) == {"RED", "BLU"}

    g = c.get("/api/integration/graph", params={"view": "modules"}).json()
    assert {n["id"] for n in g["nodes"]} >= {"erp.plan", "mes.wo", "plant.cells", "ai.pdm"}
    edges = {(e["source"], e["target"]) for e in g["edges"]}
    assert {("erp.plan", "erp.pro"), ("erp.pro", "mes.wo"), ("mes.result", "erp.pro")} <= edges
    d = c.get("/api/integration/graph", params={"view": "documents"}).json()
    groups = {n["group"] for n in d["nodes"]}
    assert {"SO", "PS", "PP", "PRO", "WO", "CELL", "LOT", "SH"} <= groups
    edges = {(e["source"].split(":")[0], e["target"].split(":")[0]) for e in d["edges"]}
    assert {("SO", "PP"), ("PP", "PRO"), ("PRO", "WO"), ("WO", "CELL"), ("LOT", "SH")} <= edges
