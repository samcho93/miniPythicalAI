"""ERP 기준정보 · 수요 파일 가져오기 / 내보내기 (`minifactory.erp-master.v1`).

실제 ERP 도입 때의 데이터 이관(마스터 업로드)처럼: 파일 → 검증(미리 보기) → 적용 → 이력.
- items · boms · customers · suppliers: 코드 기준 생성/갱신(BOM 은 상위 품목 단위로 교체)
- stock: mode=set 이면 실사 재고로 맞춤(차이만 재고 조정 기록)
- sales_orders: 고객 발주 번호(customer_po) 기준으로 한 번만 생성(다시 불러와도 중복 없음)
검증 오류가 하나라도 있으면 적용하지 않습니다(422 + 오류 목록).
"""

from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from erp_api.service import SERVICE, post_txn
from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.enums import ItemType, OrderStatus, TxnType
from factory_common.models import (
    Bom,
    Customer,
    Inventory,
    Item,
    MasterImport,
    SalesOrder,
    SalesOrderLine,
    Supplier,
)
from factory_common.samples import list_samples, load_sample

router = APIRouter(prefix="/data", tags=["data-exchange"])
FORMAT = "minifactory.erp-master.v1"


class ImportIn(BaseModel):
    file_name: str = Field(default="upload.json", max_length=200)
    content: dict[str, Any]
    dry_run: bool = True


def _today() -> date:
    from datetime import datetime

    return datetime.now().astimezone().date()


class _Ctx:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.summary: dict[str, dict[str, int]] = {}
        self.items = {i.code: i for i in db.scalars(select(Item))}
        self.customers = {c.code: c for c in db.scalars(select(Customer))}

    def count(self, section: str, kind: str, n: int = 1) -> None:
        sec = self.summary.setdefault(section, {})
        sec[kind] = sec.get(kind, 0) + n


def _validate(ctx: _Ctx, c: dict[str, Any]) -> None:
    if c.get("format") != FORMAT:
        ctx.errors.append(f"파일 형식이 다릅니다: format={c.get('format')!r} (필요: {FORMAT})")
        return
    new_items = {str(i.get("code")) for i in c.get("items", [])}
    known = set(ctx.items) | new_items
    types = {t.value for t in ItemType}
    for n, it in enumerate(c.get("items", []), 1):
        if not it.get("code") or not it.get("name"):
            ctx.errors.append(f"items[{n}]: code · name 필수")
        if it.get("item_type") not in types:
            ctx.errors.append(f"items[{n}] {it.get('code')}: item_type 은 {sorted(types)} 중 하나")
    for n, b in enumerate(c.get("boms", []), 1):
        if b.get("parent") not in known:
            ctx.errors.append(f"boms[{n}]: 상위 품목 없음 {b.get('parent')}")
        for comp in b.get("components", []):
            if comp.get("item") not in known:
                ctx.errors.append(f"boms[{n}] {b.get('parent')}: 자재 없음 {comp.get('item')}")
            if not isinstance(comp.get("qty_per"), int | float) or comp["qty_per"] <= 0:
                ctx.errors.append(f"boms[{n}] {b.get('parent')}: qty_per 는 양수")
    stock = c.get("stock") or {}
    for ln in stock.get("lines", []):
        if ln.get("item") not in known:
            ctx.errors.append(f"stock: 품목 없음 {ln.get('item')}")
        if not isinstance(ln.get("qty"), int) or ln["qty"] < 0:
            ctx.errors.append(f"stock {ln.get('item')}: qty 는 0 이상 정수")
    cust = set(ctx.customers) | {str(x.get("code")) for x in c.get("customers", [])}
    for n, so in enumerate(c.get("sales_orders", []), 1):
        ref = so.get("customer_po") or f"#{n}"
        if not so.get("customer_po"):
            ctx.errors.append(f"sales_orders[{n}]: customer_po(고객 발주 번호) 필수")
        if so.get("customer") not in cust:
            ctx.errors.append(f"수주 {ref}: 고객 없음 {so.get('customer')}")
        if not so.get("lines"):
            ctx.errors.append(f"수주 {ref}: 품목 줄 없음")
        for ln in so.get("lines", []):
            if ln.get("item") not in known:
                ctx.errors.append(f"수주 {ref}: 품목 없음 {ln.get('item')}")
            if not isinstance(ln.get("qty"), int) or ln["qty"] <= 0:
                ctx.errors.append(f"수주 {ref} {ln.get('item')}: qty 는 양의 정수")


def _apply(ctx: _Ctx, c: dict[str, Any], actor: str, dry: bool) -> None:
    db = ctx.db
    for it in c.get("items", []):
        cur = ctx.items.get(it["code"])
        fields = {k: it[k] for k in ("name", "item_type", "uom", "color", "unit_cost",
                                     "safety_stock", "lead_time_days") if k in it}
        if cur is None:
            ctx.count("items", "created")
            if not dry:
                cur = Item(code=it["code"], **fields)
                db.add(cur)
                db.flush()
                ctx.items[cur.code] = cur
        else:
            changed = any(getattr(cur, k) != v for k, v in fields.items())
            ctx.count("items", "updated" if changed else "unchanged")
            if changed and not dry:
                for k, v in fields.items():
                    setattr(cur, k, v)
    for b in c.get("boms", []):
        ctx.count("boms", "replaced")
        if dry:
            continue
        parent = ctx.items[b["parent"]]
        db.execute(delete(Bom).where(Bom.parent_item_id == parent.id))
        for comp in b["components"]:
            db.add(Bom(parent_item_id=parent.id, component_item_id=ctx.items[comp["item"]].id,
                       qty_per=comp["qty_per"]))
    for kind, model in (("customers", Customer), ("suppliers", Supplier)):
        current: dict[str, Any] = {x.code: x for x in db.scalars(select(model))}  # type: ignore[attr-defined]
        for row in c.get(kind, []):
            cur = current.get(row["code"])
            if cur is None:
                ctx.count(kind, "created")
                if not dry:
                    obj: Any = model(code=row["code"], name=row["name"])
                    db.add(obj)
                    db.flush()
                    if model is Customer:
                        ctx.customers[obj.code] = obj
            elif cur.name != row["name"]:
                ctx.count(kind, "updated")
                if not dry:
                    cur.name = row["name"]
            else:
                ctx.count(kind, "unchanged")
    stock = c.get("stock") or {}
    if stock.get("lines") and stock.get("mode", "set") == "set":
        for ln in stock["lines"]:
            item = ctx.items.get(ln["item"])
            on_hand = 0
            if item is not None and item.id is not None:
                on_hand = db.scalar(select(Inventory.qty_on_hand).where(
                    Inventory.item_id == item.id)) or 0
            diff = int(ln["qty"]) - on_hand
            ctx.count("stock", "adjusted" if diff else "unchanged")
            if diff and not dry and item is not None:
                post_txn(db, item.id, diff, TxnType.ADJUST, "import", "master-stock",
                         note=f"기초 재고(실사) {on_hand} → {ln['qty']}", allow_negative=True)
    for so in c.get("sales_orders", []):
        exists = db.scalar(select(SalesOrder.id).where(
            SalesOrder.customer_po == so["customer_po"]))
        if exists is not None:
            ctx.count("sales_orders", "skipped")
            ctx.warnings.append(f"수주 {so['customer_po']}: 이미 있음(건너뜀)")
            continue
        ctx.count("sales_orders", "created")
        if dry:
            continue
        due = date.fromisoformat(so["due_date"]) if so.get("due_date") else \
            _today() + timedelta(days=int(so.get("due_in_days", 3)))
        order = SalesOrder(order_no=tmp_no(), customer_id=ctx.customers[so["customer"]].id,
                           status=OrderStatus.OPEN, due_date=due,
                           priority=int(so.get("priority", 3)), customer_po=so["customer_po"],
                           lines=[])
        for ln in so["lines"]:
            item = ctx.items[ln["item"]]
            order.lines.append(SalesOrderLine(item_id=item.id, qty=int(ln["qty"]),
                                              unit_price=int(ln.get("unit_price",
                                                                    item.unit_cost))))
        db.add(order)
        db.flush()
        order.order_no = final_no("SO", order.id)
        write_audit(db, SERVICE, actor, "order.import", order.order_no,
                    {"customer_po": so["customer_po"]})


def run_import(db: Session, body: ImportIn, actor: str) -> dict[str, Any]:
    ctx = _Ctx(db)
    _validate(ctx, body.content)
    if ctx.errors:
        return {"ok": False, "dry_run": body.dry_run, "errors": ctx.errors,
                "warnings": ctx.warnings, "summary": {}}
    _apply(ctx, body.content, actor, dry=body.dry_run)
    out = {"ok": True, "dry_run": body.dry_run, "errors": [], "warnings": ctx.warnings,
           "summary": ctx.summary, "title": body.content.get("title")}
    if body.dry_run:
        db.rollback()
        return out
    db.add(MasterImport(domain="ERP", file_name=body.file_name, format=FORMAT,
                        summary=ctx.summary, imported_by=actor))
    write_audit(db, SERVICE, actor, "data.import", body.file_name, {"summary": ctx.summary})
    db.commit()
    return out


@router.get("/examples")
def examples() -> list[dict[str, str]]:
    return list_samples("ERP")


@router.get("/examples/{key}")
def example(key: str) -> dict[str, Any]:
    try:
        data = load_sample(key)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(404, "없는 예시 파일입니다.") from exc
    if data.get("format") != FORMAT:
        raise HTTPException(404, "ERP 예시 파일이 아닙니다.")
    return data


@router.post("/import")
def import_file(body: ImportIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """dry_run=true(기본): 검증 · 미리 보기만. false: 적용(오류가 있으면 422)."""
    out = run_import(db, body, actor)
    if not out["ok"] and not body.dry_run:
        raise HTTPException(422, out)
    return out


@router.get("/imports")
def imports(db: DbDep) -> list[dict[str, Any]]:
    rows = db.scalars(select(MasterImport).where(MasterImport.domain == "ERP")
                      .order_by(MasterImport.id.desc()).limit(30))
    return [{"id": r.id, "file_name": r.file_name, "format": r.format, "summary": r.summary,
             "imported_by": r.imported_by, "created_at": r.created_at.isoformat()} for r in rows]


@router.get("/export")
def export(db: DbDep, include: Literal["master", "all"] = "master") -> dict[str, Any]:
    """현재 기준정보(+ include=all 이면 미출고 수주)를 같은 형식으로 내보냅니다."""
    items = list(db.scalars(select(Item).order_by(Item.code)))
    by_id = {i.id: i.code for i in items}
    boms: dict[str, list[dict[str, Any]]] = {}
    for b in db.scalars(select(Bom)):
        boms.setdefault(by_id[b.parent_item_id], []).append(
            {"item": by_id[b.component_item_id], "qty_per": b.qty_per})
    out: dict[str, Any] = {
        "format": FORMAT, "title": "ERP 기준정보 내보내기",
        "items": [{"code": i.code, "name": i.name, "item_type": i.item_type, "uom": i.uom,
                   "color": i.color, "unit_cost": i.unit_cost, "safety_stock": i.safety_stock,
                   "lead_time_days": i.lead_time_days} for i in items],
        "boms": [{"parent": p, "components": comps} for p, comps in sorted(boms.items())],
        "customers": [{"code": c.code, "name": c.name}
                      for c in db.scalars(select(Customer).order_by(Customer.code))],
        "suppliers": [{"code": s.code, "name": s.name}
                      for s in db.scalars(select(Supplier).order_by(Supplier.code))],
        "stock": {"mode": "set", "lines": [
            {"item": by_id[inv.item_id], "qty": inv.qty_on_hand}
            for inv in db.scalars(select(Inventory)) if inv.item_id in by_id]},
    }
    if include == "all":
        cust = {c.id: c.code for c in db.scalars(select(Customer))}
        out["sales_orders"] = [{
            "customer_po": o.customer_po or o.order_no, "customer": cust[o.customer_id],
            "due_date": o.due_date.isoformat() if o.due_date else None, "priority": o.priority,
            "lines": [{"item": by_id[ln.item_id], "qty": ln.qty - ln.shipped_qty,
                       "unit_price": ln.unit_price} for ln in o.lines if ln.qty > ln.shipped_qty],
        } for o in db.scalars(select(SalesOrder).where(SalesOrder.status != OrderStatus.SHIPPED))]
    return out
