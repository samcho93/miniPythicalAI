"""데모용 시드 데이터. 여러 번 실행해도 중복 생성하지 않습니다(코드 기준 멱등).

실행:  python db/seed/seed.py   (마이그레이션 적용 후)

제품: 같은 직사각형 공작물에 색만 5종(화이트 · 레드 · 옐로 · 그린 · 블루).
완제품 FG-BOX4-{색} 1박스 = 공작물 WP-RECT-{색} 4개(BOX_CAPACITY) + 포장박스 PK-BOX 1개.
"""

from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from factory_common.cells import COLORS, piece_code, product_code
from factory_common.db import session_factory
from factory_common.enums import ItemType, OrderStatus, TxnType
from factory_common.equipment import ensure_equipment
from factory_common.models import (
    Bom,
    Customer,
    Equipment,
    Inventory,
    InventoryTxn,
    Item,
    SalesOrder,
    SalesOrderLine,
    Supplier,
)

# (코드, 이름, 유형, 단위, 색, 단가(원), 안전재고, 리드타임(일))
ITEMS: list[tuple[str, str, ItemType, str, str | None, int, int, int]] = [
    ("PK-BOX", "포장박스(빈 박스)", ItemType.PACKAGING, "EA", None, 500, 100, 2),
]
for _c in COLORS.values():
    ITEMS.append((piece_code(_c.key), f"직사각형 공작물 ({_c.name_ko})", ItemType.RAW, "EA",
                  _c.key, 300, 400, 3))
    ITEMS.append((product_code(_c.key), f"완제품 박스 {_c.name_ko} (4개입)", ItemType.FINISHED,
                  "BOX", _c.key, 2500, 0, 0))
BOMS = [(product_code(c), piece_code(c), 4) for c in COLORS] + \
       [(product_code(c), "PK-BOX", 1) for c in COLORS]
OPENING_STOCK = {"PK-BOX": 600, **{piece_code(c): 1200 for c in COLORS}}
CUSTOMERS = [("C-001", "한국대학교 실습센터"), ("C-002", "데모상사"), ("C-003", "스마트물류")]
SUPPLIERS = [("S-001", "한빛소재(공작물)"), ("S-002", "대성포장(박스)")]
# (수주 번호, 고객, 우선순위, 납기(오늘+일), [(색, 수량)])
ORDERS = [
    ("SO-DEMO-001", "C-001", 2, 1, [("WHT", 10)]),
    ("SO-DEMO-002", "C-002", 3, 2, [("RED", 15), ("BLU", 10)]),
    ("SO-DEMO-003", "C-003", 4, 3, [("YEL", 20), ("GRN", 10)]),
]


def seed(db: Session, today: date | None = None) -> dict[str, int]:
    created = {"item": 0, "bom": 0, "customer": 0, "supplier": 0, "equipment": 0,
               "inventory": 0, "order": 0}
    today = today or date.today()

    items: dict[str, Item] = {}
    for code, name, item_type, uom, color, cost, safety, lead in ITEMS:
        item = db.scalar(select(Item).where(Item.code == code))
        if item is None:
            item = Item(code=code, name=name, item_type=item_type, uom=uom, color=color,
                        unit_cost=cost, safety_stock=safety, lead_time_days=lead)
            db.add(item)
            created["item"] += 1
        items[code] = item
    db.flush()

    for parent, comp, qty in BOMS:
        exists = db.scalar(select(Bom).where(Bom.parent_item_id == items[parent].id,
                                             Bom.component_item_id == items[comp].id))
        if exists is None:
            db.add(Bom(parent_item_id=items[parent].id, component_item_id=items[comp].id,
                       qty_per=qty))
            created["bom"] += 1

    for code, qty in OPENING_STOCK.items():
        if db.scalar(select(Inventory).where(Inventory.item_id == items[code].id)) is None:
            db.add(Inventory(item_id=items[code].id, qty_on_hand=qty))
            db.add(InventoryTxn(item_id=items[code].id, txn_type=TxnType.ADJUST, qty=qty,
                                ref_type="seed", note="기초 재고"))
            created["inventory"] += 1

    customers: dict[str, Customer] = {}
    for code, name in CUSTOMERS:
        customer = db.scalar(select(Customer).where(Customer.code == code))
        if customer is None:
            customer = Customer(code=code, name=name)
            db.add(customer)
            created["customer"] += 1
        customers[code] = customer
    for code, name in SUPPLIERS:
        if db.scalar(select(Supplier).where(Supplier.code == code)) is None:
            db.add(Supplier(code=code, name=name))
            created["supplier"] += 1
    db.flush()

    n_eq = db.scalar(select(func.count()).select_from(Equipment)) or 0
    created["equipment"] = len(ensure_equipment(db)) - n_eq

    for order_no, cust, prio, due_days, lines in ORDERS:
        if db.scalar(select(SalesOrder).where(SalesOrder.order_no == order_no)) is None:
            db.add(SalesOrder(
                order_no=order_no, customer_id=customers[cust].id, status=OrderStatus.OPEN,
                priority=prio, due_date=today + timedelta(days=due_days),
                lines=[SalesOrderLine(item_id=items[product_code(c)].id, qty=q,
                                      unit_price=items[product_code(c)].unit_cost)
                       for c, q in lines]))
            created["order"] += 1

    db.commit()
    # MES 기준정보(작업장 · 라우팅 · 근무 달력 · 검사 계획)가 비어 있으면 예시 파일로 채웁니다.
    from mes_api.routers.master_data import ensure_default_master

    ensure_default_master(db)
    return created


def main() -> None:
    with session_factory()() as db:
        result = seed(db)
    print("시드 완료:", ", ".join(f"{k}={v}" for k, v in result.items()))


if __name__ == "__main__":
    main()
