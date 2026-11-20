"""MES 도메인 헬퍼."""

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.models import Equipment, Item, Lot, WorkOrder

SERVICE = "mes-api"


def get_item_by_code(db: Session, code: str) -> Item:
    item = db.scalar(select(Item).where(Item.code == code))
    if item is None:
        raise HTTPException(404, f"품목을 찾을 수 없습니다: {code}")
    return item


def get_work_order_by_no(db: Session, wo_no: str) -> WorkOrder:
    wo = db.scalar(select(WorkOrder).where(WorkOrder.wo_no == wo_no))
    if wo is None:
        raise HTTPException(404, f"작업오더를 찾을 수 없습니다: {wo_no}")
    return wo


def get_lot_by_no(db: Session, lot_no: str) -> Lot:
    lot = db.scalar(select(Lot).where(Lot.lot_no == lot_no))
    if lot is None:
        raise HTTPException(404, f"LOT 을 찾을 수 없습니다: {lot_no}")
    return lot


def get_equipment_by_code(db: Session, code: str) -> Equipment:
    eq = db.scalar(select(Equipment).where(Equipment.code == code))
    if eq is None:
        raise HTTPException(404, f"설비를 찾을 수 없습니다: {code}")
    return eq


def ensure_lot_no_free(db: Session, lot_no: str) -> None:
    if db.scalar(select(Lot.id).where(Lot.lot_no == lot_no)) is not None:
        raise HTTPException(409, f"이미 존재하는 LOT 번호입니다: {lot_no}")
