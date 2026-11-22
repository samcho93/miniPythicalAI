"""ERP ↔ MES 연동 그래프(노드 · 엣지): 두 시스템이 어떤 데이터로 이어지는지 보여 줍니다.

- view=modules: 모듈 단위(ERP 영업 · 생산계획 · 자재 · 재고 · 출고 ↔ MES 작업지시 · 디스패치 · 실적 ·
  LOT · 품질 · 설비 · 정비, 그리고 현장 설비 · 예지보전)와 그 사이 데이터 흐름 + 실제 건수.
- view=documents: 최근 문서 단위 추적(수주 → 생산계획 → 작업지시 → 설비 → 적재함 LOT → 출고, 구매 → 재고,
  예지보전 알람 → 정비 오더 → 설비). 읽기 전용 교차 조회입니다.
"""

from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_common.api import DbDep
from factory_common.cells import COLORS, cell_of, color_of_item, eq_code, equipment_label
from factory_common.models import (
    Equipment,
    InspectionLot,
    InventoryTxn,
    Item,
    Lot,
    MaintenanceOrder,
    PdmAlert,
    ProductionConfirmation,
    ProductionOrder,
    ProductionPlan,
    ProductionResult,
    ProductionSchedule,
    PurchaseOrder,
    QualityRecord,
    Routing,
    SalesOrder,
    SalesOrderLine,
    Shipment,
    ShipmentLine,
    WorkOrder,
)

router = APIRouter(prefix="/api/integration", tags=["integration"])


def _count(db: Session, model: Any) -> int:
    return int(db.scalar(select(func.count()).select_from(model)) or 0)


@router.get("/graph")
def graph(db: DbDep, view: str = "modules", limit: int = 12) -> dict[str, Any]:
    if view == "documents":
        return documents(db, min(max(limit, 1), 40))
    return modules(db)


def modules(db: Session) -> dict[str, Any]:
    c = {name: _count(db, m) for name, m in (
        ("so", SalesOrder), ("ps", ProductionSchedule), ("pp", ProductionPlan), ("po", PurchaseOrder),
        ("txn", InventoryTxn), ("sh", Shipment), ("wo", WorkOrder), ("res", ProductionResult),
        ("lot", Lot), ("qr", QualityRecord), ("mo", MaintenanceOrder), ("alert", PdmAlert),
        ("pro", ProductionOrder), ("cf", ProductionConfirmation), ("rt", Routing),
        ("qi", InspectionLot))}
    running = int(db.scalar(select(func.count()).select_from(WorkOrder).where(
        WorkOrder.status == "RUNNING")) or 0)
    cells = int(db.scalar(select(func.count(func.distinct(WorkOrder.cell_no))).where(
        WorkOrder.cell_no.is_not(None))) or 0)
    nodes = [
        # ERP
        {"id": "erp.sales", "group": "ERP", "label": "영업 · 수주", "count": c["so"], "unit": "건"},
        {"id": "erp.plan", "group": "ERP", "label": "생산계획 · 설비 배정", "count": c["ps"],
         "unit": "계획서"},
        {"id": "erp.mrp", "group": "ERP", "label": "자재소요(MRP) · 구매", "count": c["po"],
         "unit": "발주"},
        {"id": "erp.inventory", "group": "ERP", "label": "재고 · 입출고", "count": c["txn"],
         "unit": "이력"},
        {"id": "erp.shipping", "group": "ERP", "label": "출고", "count": c["sh"], "unit": "건"},
        {"id": "erp.pro", "group": "ERP", "label": "생산오더 · 자재 예약(ATP)", "count": c["pro"],
         "unit": "오더"},
        # MES
        {"id": "mes.master", "group": "MES", "label": "기준정보(라우팅 · 작업장 · 근무 · 검사)",
         "count": c["rt"], "unit": "라우팅"},
        {"id": "mes.wo", "group": "MES", "label": "작업지시", "count": c["wo"], "unit": "건"},
        {"id": "mes.dispatch", "group": "MES", "label": "디스패치(설비 배정)", "count": running,
         "unit": "진행 중"},
        {"id": "mes.result", "group": "MES", "label": "생산 실적", "count": c["res"], "unit": "건"},
        {"id": "mes.lot", "group": "MES", "label": "LOT 추적", "count": c["lot"], "unit": "LOT"},
        {"id": "mes.quality", "group": "MES", "label": "검사 LOT · 품질", "count": c["qi"],
         "unit": "검사"},
        {"id": "mes.maint", "group": "MES", "label": "설비 · 정비", "count": c["mo"],
         "unit": "정비 오더"},
        # 현장 · AI
        {"id": "plant.cells", "group": "PLANT", "label": "설비(셀) 1~4대", "count": cells,
         "unit": "대 사용"},
        {"id": "ai.pdm", "group": "AI", "label": "예지보전 AI", "count": c["alert"], "unit": "알람"},
    ]
    edges = [
        ("erp.sales", "erp.plan", "수주 잔량 → 계획 품목"),
        ("erp.plan", "erp.mrp", "BOM 전개 → 자재 소요"),
        ("erp.mrp", "erp.inventory", "구매 입고 → 재고 +"),
        ("erp.plan", "erp.pro", "생산 시작 → 생산오더(계획 줄마다)"),
        ("erp.inventory", "erp.pro", "자재 가용성(ATP) 확인 · 예약"),
        ("erp.pro", "mes.wo", "릴리스 → 생산오더 다운로드(배정 · BOM)"),
        ("mes.master", "mes.wo", "라우팅 → 공정 전개 · 작업장"),
        ("mes.wo", "mes.dispatch", "설비별 대기열"),
        ("mes.dispatch", "plant.cells", "작업 시작 · 품목(색) 전환"),
        ("plant.cells", "mes.result", "적재함 출고 → 실적"),
        ("plant.cells", "mes.lot", "공작물 → 박스 → 적재함 LOT"),
        ("plant.cells", "mes.quality", "미픽 · 불량"),
        ("mes.result", "erp.pro", "실적 확인(검사 판정 · GI · GR) → TECO"),
        ("erp.pro", "erp.inventory", "자재 출고(GI) · 완제품 입고(GR)"),
        ("mes.result", "erp.shipping", "적재함 LOT → 출고 확정"),
        ("erp.shipping", "erp.sales", "출고 수량 → 수주 상태"),
        ("plant.cells", "ai.pdm", "센서 · 비전 → 특징 · 추론"),
        ("ai.pdm", "mes.maint", "알람 → 정비 오더"),
        ("mes.maint", "plant.cells", "정비 완료 → 설비 복구"),
    ]
    # 왼쪽 → 오른쪽 업무 흐름: 수주·자재 → 계획·재고 → 작업지시·정비 → 설비·AI → 실적·LOT·품질 → 출고
    order = ["erp.sales", "erp.mrp", "erp.plan", "erp.inventory", "erp.pro", "mes.master",
             "mes.wo", "mes.dispatch", "mes.maint", "plant.cells", "ai.pdm", "mes.result",
             "mes.lot", "mes.quality", "erp.shipping"]
    cols = {"erp.sales": 0, "erp.mrp": 0, "erp.plan": 1, "erp.inventory": 1, "erp.pro": 2,
            "mes.master": 2, "mes.wo": 3, "mes.dispatch": 3, "mes.maint": 3, "plant.cells": 4,
            "ai.pdm": 4, "mes.result": 5, "mes.lot": 5, "mes.quality": 5, "erp.shipping": 6}
    for n in nodes:
        n["col"] = cols[str(n["id"])]
    nodes.sort(key=lambda n: (n["col"], order.index(str(n["id"]))))
    return {"view": "modules", "nodes": nodes,
            "edges": [{"source": a, "target": b, "label": lbl} for a, b, lbl in edges]}


def documents(db: Session, limit: int) -> dict[str, Any]:
    """최근 수주 · 계획서부터 따라가는 문서 추적 그래프."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, str]] = []

    def node(nid: str, group: str, label: str, sub: str = "", **extra: Any) -> str:
        nodes.setdefault(nid, {"id": nid, "group": group, "label": label, "sub": sub, **extra})
        return nid

    def edge(a: str, b: str, label: str = "") -> None:
        if not any(e["source"] == a and e["target"] == b for e in edges):
            edges.append({"source": a, "target": b, "label": label})

    items = {i.id: i for i in db.scalars(select(Item))}

    def color_extra(item_id: int) -> dict[str, Any]:
        color = color_of_item(items[item_id].code) if item_id in items else None
        return {"hex": COLORS[color].hex} if color else {}

    orders = db.scalars(select(SalesOrder).order_by(SalesOrder.id.desc()).limit(limit)).all()
    so_line_to_order = {}
    for o in orders:
        node(f"SO:{o.order_no}", "SO", o.order_no, f"수주 · {o.status}")
        for ln in o.lines:
            so_line_to_order[ln.id] = o.order_no
    plans = db.scalars(select(ProductionPlan).order_by(ProductionPlan.id.desc())
                       .limit(limit * 3)).all()
    wo_set: set[str] = set()
    for p in plans:
        it = items.get(p.item_id)
        pid = node(f"PP:{p.plan_no}", "PP", p.plan_no,
                   f"{it.code if it else ''} {p.planned_qty}박스 · {p.status}",
                   **color_extra(p.item_id))
        if p.sales_order_line_id in so_line_to_order:
            edge(f"SO:{so_line_to_order[p.sales_order_line_id]}", pid, "계획")
        if p.schedule_id:
            sc = db.get(ProductionSchedule, p.schedule_id)
            if sc is not None:
                sid = node(f"PS:{sc.schedule_no}", "PS", sc.schedule_no, f"계획서 · {sc.status}")
                edge(sid, pid, "포함")
        pro = db.scalar(select(ProductionOrder).where(ProductionOrder.plan_id == p.id))
        src = pid
        if pro is not None:
            src = node(f"PRO:{pro.pro_no}", "PRO", pro.pro_no,
                       f"{pro.confirmed_qty}/{pro.qty} · {pro.status}", **color_extra(p.item_id))
            edge(pid, src, "생산오더")
        for wo_no in (p.work_order_nos or ([p.work_order_no] if p.work_order_no else [])):
            wo_set.add(wo_no)
            edge(src, f"WO:{wo_no}", "릴리스" if pro is not None else "작업지시")
    wos = db.scalars(select(WorkOrder).where(
        (WorkOrder.wo_no.in_(wo_set)) | (WorkOrder.id.in_(
            select(WorkOrder.id).order_by(WorkOrder.id.desc()).limit(limit))))).all()
    for w in wos:
        wid = node(f"WO:{w.wo_no}", "WO", w.wo_no, f"{w.good_qty}/{w.target_qty} · {w.status}",
                   **color_extra(w.item_id))
        if w.cell_no:
            cid = node(f"CELL:{w.cell_no}", "CELL", equipment_label(eq_code("LINE", w.cell_no)),
                       "설비")
            edge(wid, cid, f"순서 {w.seq}")
        for res in db.scalars(select(ProductionResult).where(
                ProductionResult.work_order_id == w.id).limit(6)):
            lot = db.get(Lot, res.lot_id)
            if lot is None:
                continue
            lid = node(f"LOT:{lot.lot_no}", "LOT", lot.lot_no, f"적재함 · 박스 {res.good_qty}")
            edge(f"CELL:{w.cell_no}" if w.cell_no else wid, lid, "실적")
            edge(wid, lid, "")
            for sl in db.scalars(select(ShipmentLine).where(ShipmentLine.lot_no == lot.lot_no)):
                sh = db.get(Shipment, sl.shipment_id)
                if sh is None:
                    continue
                shid = node(f"SH:{sh.shipment_no}", "SH", sh.shipment_no, f"출고 · {sh.status}")
                edge(lid, shid, "출고")
                so_line = db.get(SalesOrderLine, sl.sales_order_line_id)
                if so_line is not None:
                    so = db.get(SalesOrder, so_line.sales_order_id)
                    if so is not None:
                        edge(shid, node(f"SO:{so.order_no}", "SO", so.order_no,
                                        f"수주 · {so.status}"), "납품")
    for po in db.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc()).limit(6)):
        it = items.get(po.item_id)
        pid = node(f"PO:{po.po_no}", "PO", po.po_no, f"구매 {po.qty} · {po.status}",
                   **color_extra(po.item_id))
        edge(pid, node(f"ITEM:{it.code if it else po.item_id}", "ITEM",
                       it.code if it else str(po.item_id), "자재 재고"), "입고")
    for a in db.scalars(select(PdmAlert).order_by(PdmAlert.id.desc()).limit(6)):
        eq = db.get(Equipment, a.equipment_id)
        code = eq.code if eq else "?"
        aid = node(f"AL:{a.id}", "ALERT", f"알람 #{a.id}", f"{a.level} · {code}")
        cell = cell_of(code)
        if cell:
            edge(node(f"CELL:{cell}", "CELL", equipment_label(eq_code("LINE", cell)), "설비"),
                 aid, "예지보전")
        if a.maintenance_order_id:
            mo = db.get(MaintenanceOrder, a.maintenance_order_id)
            if mo is not None:
                mid = node(f"MO:{mo.mo_no}", "MO", mo.mo_no, f"정비 · {mo.status}")
                edge(aid, mid, "정비 오더")
    return {"view": "documents", "nodes": list(nodes.values()), "edges": edges}
