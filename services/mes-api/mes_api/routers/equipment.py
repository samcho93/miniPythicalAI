"""설비 상태, 알람, 정비 오더."""

from collections.abc import Sequence
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from factory_common.api import ActorDep, DbDep, final_no, tmp_no, write_audit
from factory_common.enums import MaintenanceStatus
from factory_common.models import Alarm, Equipment, EquipmentStateLog, MaintenanceOrder
from mes_api.schemas import (
    AlarmIn,
    AlarmOut,
    EquipmentIn,
    EquipmentOut,
    EquipmentStateIn,
    MaintenanceIn,
    MaintenanceOut,
)
from mes_api.service import SERVICE, get_equipment_by_code

router = APIRouter()


# --- 설비 --------------------------------------------------------------------
@router.get("/equipment", response_model=list[EquipmentOut], tags=["equipment"])
def list_equipment(db: DbDep) -> Sequence[Equipment]:
    return db.scalars(select(Equipment).order_by(Equipment.code)).all()


@router.post("/equipment", response_model=EquipmentOut, status_code=201, tags=["equipment"])
def create_equipment(body: EquipmentIn, db: DbDep, actor: ActorDep) -> Equipment:
    if db.scalar(select(Equipment).where(Equipment.code == body.code)) is not None:
        raise HTTPException(409, f"이미 존재하는 설비 코드입니다: {body.code}")
    eq = Equipment(**body.model_dump())
    db.add(eq)
    write_audit(db, SERVICE, actor, "equipment.create", body.code, body.model_dump())
    db.commit()
    return eq


@router.post("/equipment/{code}/state", response_model=EquipmentOut, tags=["equipment"])
def set_equipment_state(
    code: str, body: EquipmentStateIn, db: DbDep, actor: ActorDep
) -> Equipment:
    """설비 상태 '기록'입니다. 실제 장비를 움직이는 명령이 아닙니다(명령은 line-api 담당)."""
    eq = get_equipment_by_code(db, code)
    if eq.state != body.state:
        eq.state = body.state
        db.add(EquipmentStateLog(equipment_id=eq.id, state=body.state, reason=body.reason))
        write_audit(db, SERVICE, actor, "equipment.state", code, body.model_dump())
        db.commit()
    return eq


# --- 알람 --------------------------------------------------------------------
@router.get("/alarms", response_model=list[AlarmOut], tags=["alarms"])
def list_alarms(db: DbDep, active: bool | None = None, limit: int = 200) -> Sequence[Alarm]:
    stmt = select(Alarm).order_by(Alarm.id.desc()).limit(min(max(limit, 1), 1000))
    if active is True:
        stmt = stmt.where(Alarm.cleared_at.is_(None))
    elif active is False:
        stmt = stmt.where(Alarm.cleared_at.is_not(None))
    return db.scalars(stmt).all()


@router.post("/alarms", response_model=AlarmOut, status_code=201, tags=["alarms"])
def raise_alarm(body: AlarmIn, db: DbDep, actor: ActorDep) -> Alarm:
    eq = get_equipment_by_code(db, body.equipment_code)
    alarm = Alarm(
        equipment_id=eq.id, code=body.code, severity=body.severity, message=body.message
    )
    db.add(alarm)
    write_audit(db, SERVICE, actor, "alarm.raise", body.equipment_code, body.model_dump())
    db.commit()
    return alarm


@router.post("/alarms/{alarm_id}/clear", response_model=AlarmOut, tags=["alarms"])
def clear_alarm(alarm_id: int, db: DbDep, actor: ActorDep) -> Alarm:
    """MES 알람 '기록'의 해제입니다. 장비 이상·인터락 해제와는 무관합니다(불변 원칙 2)."""
    alarm = db.get(Alarm, alarm_id)
    if alarm is None:
        raise HTTPException(404, "알람을 찾을 수 없습니다.")
    if alarm.cleared_at is None:
        alarm.cleared_at = datetime.now(UTC)
        write_audit(db, SERVICE, actor, "alarm.clear", str(alarm_id), {})
        db.commit()
    return alarm


# --- 정비 --------------------------------------------------------------------
@router.get("/maintenance", response_model=list[MaintenanceOut], tags=["maintenance"])
def list_maintenance(
    db: DbDep, status: MaintenanceStatus | None = None
) -> Sequence[MaintenanceOrder]:
    stmt = select(MaintenanceOrder).order_by(MaintenanceOrder.id.desc())
    if status:
        stmt = stmt.where(MaintenanceOrder.status == status)
    return db.scalars(stmt).all()


@router.post("/maintenance", response_model=MaintenanceOut, status_code=201, tags=["maintenance"])
def create_maintenance(body: MaintenanceIn, db: DbDep, actor: ActorDep) -> MaintenanceOrder:
    eq = get_equipment_by_code(db, body.equipment_code)
    mo = MaintenanceOrder(
        mo_no=tmp_no(), equipment_id=eq.id, status=MaintenanceStatus.OPEN,
        source=body.source, description=body.description,
    )
    db.add(mo)
    db.flush()
    mo.mo_no = final_no("MO", mo.id)
    write_audit(db, SERVICE, actor, "maintenance.create", mo.mo_no, body.model_dump())
    db.commit()
    return mo


@router.post("/maintenance/{mo_id}/close", response_model=MaintenanceOut, tags=["maintenance"])
def close_maintenance(mo_id: int, db: DbDep, actor: ActorDep) -> MaintenanceOrder:
    mo = db.get(MaintenanceOrder, mo_id)
    if mo is None:
        raise HTTPException(404, "정비 오더를 찾을 수 없습니다.")
    if mo.status != MaintenanceStatus.CLOSED:
        mo.status = MaintenanceStatus.CLOSED
        mo.closed_at = datetime.now(UTC)
        write_audit(db, SERVICE, actor, "maintenance.close", mo.mo_no, {})
        db.commit()
    return mo
