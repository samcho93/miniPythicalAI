"""기준정보: 품목, BOM, 고객."""

from collections.abc import Sequence

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import aliased

from erp_api.schemas import BomIn, BomOut, CustomerIn, CustomerOut, ItemIn, ItemOut
from erp_api.service import SERVICE, get_item_by_code
from factory_common.api import ActorDep, DbDep, write_audit
from factory_common.models import Bom, Customer, Item

router = APIRouter()


@router.get("/items", response_model=list[ItemOut], tags=["items"])
def list_items(db: DbDep) -> Sequence[Item]:
    return db.scalars(select(Item).order_by(Item.code)).all()


@router.post("/items", response_model=ItemOut, status_code=201, tags=["items"])
def create_item(body: ItemIn, db: DbDep, actor: ActorDep) -> Item:
    if db.scalar(select(Item).where(Item.code == body.code)) is not None:
        raise HTTPException(409, f"이미 존재하는 품목 코드입니다: {body.code}")
    item = Item(**body.model_dump())
    db.add(item)
    write_audit(db, SERVICE, actor, "item.create", body.code, body.model_dump(mode="json"))
    db.commit()
    return item


@router.get("/boms", response_model=list[BomOut], tags=["boms"])
def list_boms(db: DbDep, parent_code: str | None = None) -> list[BomOut]:
    parent, comp = aliased(Item), aliased(Item)
    stmt = (
        select(Bom.id, parent.code, comp.code, Bom.qty_per)
        .join(parent, Bom.parent_item_id == parent.id)
        .join(comp, Bom.component_item_id == comp.id)
        .order_by(parent.code, comp.code)
    )
    if parent_code:
        stmt = stmt.where(parent.code == parent_code)
    return [
        BomOut(id=i, parent_code=p, component_code=c, qty_per=q)
        for i, p, c, q in db.execute(stmt)
    ]


@router.post("/boms", response_model=BomOut, status_code=201, tags=["boms"])
def create_bom(body: BomIn, db: DbDep, actor: ActorDep) -> BomOut:
    if body.parent_code == body.component_code:
        raise HTTPException(422, "부모 품목과 구성 품목이 같을 수 없습니다.")
    parent = get_item_by_code(db, body.parent_code)
    comp = get_item_by_code(db, body.component_code)
    exists = db.scalar(
        select(Bom).where(Bom.parent_item_id == parent.id, Bom.component_item_id == comp.id)
    )
    if exists is not None:
        raise HTTPException(409, "이미 등록된 BOM 구성입니다.")
    bom = Bom(parent_item_id=parent.id, component_item_id=comp.id, qty_per=body.qty_per)
    db.add(bom)
    write_audit(db, SERVICE, actor, "bom.create", body.parent_code, body.model_dump())
    db.commit()
    return BomOut(id=bom.id, **body.model_dump())


@router.get("/customers", response_model=list[CustomerOut], tags=["customers"])
def list_customers(db: DbDep) -> Sequence[Customer]:
    return db.scalars(select(Customer).order_by(Customer.code)).all()


@router.post("/customers", response_model=CustomerOut, status_code=201, tags=["customers"])
def create_customer(body: CustomerIn, db: DbDep, actor: ActorDep) -> Customer:
    if db.scalar(select(Customer).where(Customer.code == body.code)) is not None:
        raise HTTPException(409, f"이미 존재하는 고객 코드입니다: {body.code}")
    customer = Customer(**body.model_dump())
    db.add(customer)
    write_audit(db, SERVICE, actor, "customer.create", body.code, body.model_dump())
    db.commit()
    return customer
