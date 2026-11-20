"""데모용 시드 데이터. 여러 번 실행해도 중복 생성하지 않습니다(코드 기준 멱등).

실행:  python db/seed/seed.py   (마이그레이션 적용 후)
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.db import session_factory
from factory_common.enums import ItemType, OrderStatus, TxnType
from factory_common.models import (
    Bom,
    Customer,
    Equipment,
    Inventory,
    InventoryTxn,
    Item,
    SalesOrder,
    SalesOrderLine,
)
from factory_common.settings import get_settings

ITEMS = [
    ("WP-RECT", "직사각형 공작물", ItemType.RAW, "EA"),
    ("PK-BOX", "포장박스(빈 박스)", ItemType.PACKAGING, "EA"),
    ("FG-BOX4", "완제품 박스(공작물 4개입)", ItemType.FINISHED, "BOX"),
]
# 완제품 1박스 = 공작물 4개(BOX_CAPACITY) + 포장박스 1개
BOMS = [("FG-BOX4", "WP-RECT", 4), ("FG-BOX4", "PK-BOX", 1)]
OPENING_STOCK = {"WP-RECT": 2000, "PK-BOX": 500}
CUSTOMERS = [("C-001", "한국대학교 실습센터"), ("C-002", "데모상사")]
EQUIPMENT = [
    ("CONV-01", "공급 컨베이어", "CONVEYOR"),
    ("DELTA-01", "델타 로봇", "DELTA_ROBOT"),
    ("UR3-01", "UR3 협동로봇", "UR_ROBOT"),
    ("CAM-A", "카메라 A (공작물 검출)", "CAMERA"),
    ("CAM-B", "카메라 B (예지보전 비전)", "CAMERA"),
]


def seed(db: Session) -> dict[str, int]:
    created = {"item": 0, "bom": 0, "customer": 0, "equipment": 0, "inventory": 0, "order": 0}
    line_id = get_settings().line_id

    items: dict[str, Item] = {}
    for code, name, item_type, uom in ITEMS:
        item = db.scalar(select(Item).where(Item.code == code))
        if item is None:
            item = Item(code=code, name=name, item_type=item_type, uom=uom)
            db.add(item)
            created["item"] += 1
        items[code] = item
    db.flush()

    for parent, comp, qty in BOMS:
        exists = db.scalar(
            select(Bom).where(
                Bom.parent_item_id == items[parent].id, Bom.component_item_id == items[comp].id
            )
        )
        if exists is None:
            db.add(
                Bom(parent_item_id=items[parent].id, component_item_id=items[comp].id, qty_per=qty)
            )
            created["bom"] += 1

    for code, qty in OPENING_STOCK.items():
        if db.scalar(select(Inventory).where(Inventory.item_id == items[code].id)) is None:
            db.add(Inventory(item_id=items[code].id, qty_on_hand=qty))
            db.add(
                InventoryTxn(
                    item_id=items[code].id, txn_type=TxnType.ADJUST, qty=qty,
                    ref_type="seed", note="기초 재고",
                )
            )
            created["inventory"] += 1

    customers: dict[str, Customer] = {}
    for code, name in CUSTOMERS:
        customer = db.scalar(select(Customer).where(Customer.code == code))
        if customer is None:
            customer = Customer(code=code, name=name)
            db.add(customer)
            created["customer"] += 1
        customers[code] = customer
    db.flush()

    for code, name, eq_type in EQUIPMENT:
        if db.scalar(select(Equipment).where(Equipment.code == code)) is None:
            db.add(Equipment(code=code, name=name, equipment_type=eq_type, line_id=line_id))
            created["equipment"] += 1

    if db.scalar(select(SalesOrder).where(SalesOrder.order_no == "SO-DEMO-001")) is None:
        db.add(
            SalesOrder(
                order_no="SO-DEMO-001",
                customer_id=customers["C-001"].id,
                status=OrderStatus.OPEN,
                lines=[SalesOrderLine(item_id=items["FG-BOX4"].id, qty=10)],  # 적재함 2개 분량
            )
        )
        created["order"] += 1

    db.commit()
    return created


def main() -> None:
    with session_factory()() as db:
        result = seed(db)
    print("시드 완료:", ", ".join(f"{k}={v}" for k, v in result.items()))


if __name__ == "__main__":
    main()
