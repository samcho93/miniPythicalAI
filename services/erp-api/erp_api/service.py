"""ERP 도메인 헬퍼 (품목 조회, 재고 증감)."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.enums import TxnType
from factory_common.models import Inventory, InventoryTxn, Item

SERVICE = "erp-api"


def get_item_by_code(db: Session, code: str) -> Item:
    item = db.scalar(select(Item).where(Item.code == code))
    if item is None:
        raise HTTPException(404, f"품목을 찾을 수 없습니다: {code}")
    return item


def post_txn(
    db: Session,
    item_id: int,
    qty: int,
    txn_type: TxnType,
    ref_type: str | None = None,
    ref_no: str | None = None,
    note: str | None = None,
    allow_negative: bool = False,
) -> Inventory:
    """재고를 qty 만큼 증감하고 이력을 남깁니다. 커밋은 호출자가 수행합니다."""
    inv = db.scalar(select(Inventory).where(Inventory.item_id == item_id).with_for_update())
    if inv is None:
        inv = Inventory(item_id=item_id, qty_on_hand=0)
        db.add(inv)
    if inv.qty_on_hand + qty < 0 and not allow_negative:
        raise HTTPException(
            409, f"재고 부족: 품목 ID {item_id} 현재 {inv.qty_on_hand}, 요청 {-qty}"
        )
    inv.qty_on_hand += qty
    db.add(
        InventoryTxn(
            item_id=item_id, txn_type=txn_type, qty=qty, ref_type=ref_type, ref_no=ref_no, note=note
        )
    )
    return inv
