"""기업 운영 흐름(ERP L4 → MES L3 → ERP) — 시뮬레이션 검증.

예시 파일(ERP 기준정보 · 수요, MES 기준정보) 가져오기 → 수주로 생산계획서 → 확정 → 릴리스 때 자재 가용성(ATP)
부족 → 구매 발주 · 입고 → 릴리스(생산오더 → MES 다운로드: 작업지시 · 공정) → 설비 실행 →
적재함마다 검사 LOT · 실적 확인(자재 출고 GI · 완제품 입고 GR) → 생산오더 TECO → 출고.
"""

from typing import Any

from tests.conftest import Plant


def _import(p: Plant, base: str, key: str) -> dict[str, Any]:
    content = p.client.get(f"{base}/examples/{key}").json()
    dry = p.client.post(f"{base}/import", json={"file_name": f"{key}.json", "content": content,
                                               "dry_run": True}).json()
    assert dry["ok"] and dry["dry_run"], dry
    applied = p.client.post(f"{base}/import", json={"file_name": f"{key}.json",
                                                   "content": content, "dry_run": False})
    assert applied.status_code == 200, applied.text
    return applied.json()


def _stock(p: Plant) -> dict[str, int]:
    return {r["item_code"]: r["qty_on_hand"] for r in p.client.get("/api/erp/inventory").json()}


def test_import_validation_rejects_bad_file(plant: Plant) -> None:
    bad = {"format": "minifactory.erp-master.v1",
           "boms": [{"parent": "NOPE", "components": [{"item": "PK-BOX", "qty_per": 0}]}],
           "sales_orders": [{"customer": "C-999", "lines": []}]}
    r = plant.client.post("/api/erp/data/import", json={"content": bad, "dry_run": False})
    assert r.status_code == 422
    errs = r.json()["detail"]["errors"]
    assert any("NOPE" in e for e in errs) and any("customer_po" in e for e in errs)
    r = plant.client.post("/api/mes/master/import", json={
        "content": {"format": "x"}, "dry_run": True}).json()
    assert not r["ok"] and "형식" in r["errors"][0]


def test_files_to_erp_plan_to_mes_execution_and_back(plant: Plant) -> None:
    p = plant
    erp = _import(p, "/api/erp/data", "erp_master")
    assert erp["summary"]["stock"]["adjusted"] >= 5
    assert _stock(p)["WP-RECT-GRN"] == 40
    demand = _import(p, "/api/erp/data", "erp_demand")
    assert demand["summary"]["sales_orders"]["created"] == 4
    again = _import(p, "/api/erp/data", "erp_demand")  # 같은 파일 다시: 중복 수주 없음
    assert again["summary"]["sales_orders"]["skipped"] == 4
    mes = _import(p, "/api/mes/master", "mes_master")
    assert mes["ok"]
    m = p.client.get("/api/mes/master").json()
    assert len(m["work_centers"]) == 20 and m["routings"][0]["code"] == "RT-BOX4"
    assert m["shift_calendar"]["net_hours"] == 8.0

    orders = [o for o in p.client.get("/api/erp/orders").json() if o.get("customer_po")]
    assert len(orders) == 4
    sc = p.client.post("/api/erp/schedules/from-orders", json={
        "order_ids": [o["id"] for o in orders], "name": "이번 주 수주 생산"}).json()
    assert p.client.post(f"/api/erp/schedules/{sc['id']}/confirm").status_code == 200

    # 릴리스: 그린 공작물 40개 < 15박스 × 4 = 60 → 자재 부족으로 막힘(생산오더는 생성 상태로 남음)
    r = p.client.post(f"/api/erp/schedules/{sc['id']}/release")
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "MATERIAL_SHORTAGE"
    short = {x["item_code"]: x["shortage"] for x in detail["atp"]["rows"] if x["shortage"] > 0}
    assert short == {"WP-RECT-GRN": 20}
    pros = p.client.get("/api/erp/production-orders").json()
    assert len(pros) == 7 and all(x["status"] == "CREATED" for x in pros)  # 수주 라인당 1건

    # 구매 발주 → 입고 → 다시 릴리스
    po = p.client.post("/api/erp/purchase-orders", json={"item_code": "WP-RECT-GRN",
                                                         "qty": 100}).json()
    assert p.client.post(f"/api/erp/purchase-orders/{po['id']}/receive", json={}).status_code \
        == 200
    r = p.client.post(f"/api/erp/schedules/{sc['id']}/release")
    assert r.status_code == 200, r.text
    pros = {x["pro_no"]: x for x in p.client.get("/api/erp/production-orders").json()}
    assert all(x["status"] == "RELEASED" and x["work_order_nos"] for x in pros.values())
    res = {x["item_code"]: x["reserved"] for x in
           p.client.get("/api/erp/production-orders/reservations").json()}
    assert res["WP-RECT-GRN"] == 60 and res["PK-BOX"] == sum(x["qty"] for x in pros.values())

    # MES: 생산오더 수신 → 작업지시 + 라우팅 공정 5개(작업장 = 역할 × 배정 설비)
    mes_orders = {o["pro_no"]: o for o in p.client.get("/api/mes/production-orders").json()}
    assert set(mes_orders) == set(pros)
    wo = next(iter(mes_orders.values()))["work_orders"][0]
    assert [o["op_no"] for o in wo["operations"]] == [10, 20, 30, 40, 50]
    assert wo["operations"][2]["work_center"] == f"WC-PICK-{wo['cell_no']:02d}"
    assert wo["components"] and wo["routing_code"] == "RT-BOX4"

    # 설비 실행(설비 4대 · 계획 따라 운전): 가장 작은 오더가 끝날 때까지
    p.client.put("/api/line/cells", json={"count": 4, "confirm": True})
    p.runtime.advance(1)
    target = min(pros.values(), key=lambda x: x["qty"])
    for _ in range(40):
        p.runtime.advance(15)
        cur = p.client.get(f"/api/erp/production-orders/{target['pro_no']}").json()
        if cur["status"] == "TECO":
            break
    assert cur["status"] == "TECO", cur
    assert cur["confirmed_qty"] >= cur["qty"] and cur["confirmations"]
    conf = cur["confirmations"][0]
    assert conf["inspection"] == "ACCEPT"
    gi = {m["item_code"]: m["qty"] for m in conf["movements"] if m["movement"] == "GI"}
    gr = [m for m in conf["movements"] if m["movement"] == "GR"]
    assert gi["PK-BOX"] == conf["yield_qty"] and gi[f"WP-RECT-{cur['color']}"] >= 4 * conf[
        "yield_qty"]
    assert gr[0]["qty"] == conf["yield_qty"] and gr[0]["item_code"] == cur["item_code"]
    issued = {c["item_code"]: c["issued"] for c in cur["components"]}
    assert issued["PK-BOX"] >= cur["qty"]

    # MES: 공정 진행 · 검사 LOT, 작업지시 완료 → 공정 완료
    wos = mes_orders[target["pro_no"]]["work_orders"]
    detail = p.client.get(f"/api/mes/production-orders/work-orders/{wos[0]['wo_no']}").json()
    assert detail["status"] == "COMPLETED"
    assert all(o["status"] == "DONE" and o["qty_done"] >= 5 for o in detail["operations"])
    assert detail["inspections"] and detail["inspections"][0]["decision"] == "ACCEPT"
    assert {r["code"] for r in detail["inspections"][0]["results"]} == {"BOXES", "PCS", "NG"}
    insp = p.client.get("/api/mes/production-orders/inspection-lots").json()
    assert insp and insp[0]["insp_no"].startswith("QI-")

    # 출고: TECO 된 오더의 수주 라인이 출고됨(완제품 재고 → 고객)
    ships = p.client.get("/api/erp/shipments").json()
    assert ships and all(s["status"] == "CONFIRMED" for s in ships)
    assert p.client.get("/api/erp/data/imports").json()[0]["file_name"] == "erp_demand.json"
