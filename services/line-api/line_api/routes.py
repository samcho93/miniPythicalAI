"""/api/line/* 와 /sim/* 라우트.

명령 안전 규칙(불변 원칙 2·3):
- 상위 명령(start/stop/pause/resume/reset)만 허용, 로봇 조깅·좌표 이동 API 는 없습니다.
- confirm=true(확인 단계)와 X-Actor(요청자) 필수, 모든 요청을 audit_log 에 기록합니다(거부 포함).
- HW_MODE=real 에서는 SAFETY_CHECKLIST_ACK(안전 점검표 통과일)가 없으면 명령을 거부합니다.
- 명령은 PLC 펄스 비트로만 전달되며 인터락·비상정지 판단은 PLC/하드와이어가 합니다.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal, Protocol

from fastapi import APIRouter, Depends, Header, HTTPException, Request, WebSocket
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from factory_common.api import DbDep, decode_actor, write_audit
from factory_common.db import session_factory
from factory_common.models import AuditLog, Equipment, FaultInjectionEvent, SensorReading
from factory_common.twin import LineSnapshot, SensorValue

router = APIRouter(prefix="/api/line", tags=["line"])
sim_router = APIRouter(prefix="/sim", tags=["simulator"])


class RuntimeLike(Protocol):
    settings: Any
    cfg: Any
    gateway: Any
    sim: Any
    maintenance: Any

    def inject_fault(self, fault_type: str, severity: float, duration_s: float | None,
                     ramp_s: float = 0.0, start_severity: float = 0.0) -> Any: ...
    def clear_fault(self, fault_id: int) -> Any: ...
    def set_io(self, signal: str, value: bool) -> dict[str, bool]: ...


def get_runtime(request: Request) -> RuntimeLike:
    rt: RuntimeLike | None = getattr(request.app.state, "runtime", None)
    if rt is None:
        raise HTTPException(503, "라인 런타임이 실행 중이 아닙니다.")
    return rt


RtDep = Annotated[RuntimeLike, Depends(get_runtime)]


# --- 상태 --------------------------------------------------------------------
@router.get("/state", response_model=LineSnapshot)
def state(rt: RtDep) -> LineSnapshot:
    snap: LineSnapshot = rt.gateway.snapshot()
    return snap


@router.get("/config")
def config(rt: RtDep) -> dict[str, Any]:
    data: dict[str, Any] = rt.cfg.data
    return data


@router.websocket("/ws")
async def ws(websocket: WebSocket, hz: float = 10.0) -> None:
    rt: RuntimeLike | None = getattr(websocket.app.state, "runtime", None)
    await websocket.accept()
    if rt is None:
        await websocket.close(code=1011)
        return
    period = 1.0 / min(max(hz, 1.0), 30.0)
    try:
        while True:
            snap = rt.gateway.snapshot()
            await websocket.send_text(snap.model_dump_json())
            await asyncio.sleep(period)
    except (WebSocketDisconnect, RuntimeError):
        return


@router.get("/events")
def events(rt: RtDep, limit: int = 50) -> list[dict[str, Any]]:
    return list(rt.gateway.events)[: min(max(limit, 1), 300)]


# --- 상위 명령 ----------------------------------------------------------------
class CommandIn(BaseModel):
    command: Literal["start", "stop", "pause", "resume", "reset"]
    confirm: bool = Field(default=False, description="화면의 확인 대화상자를 거친 경우 true")


@router.post("/commands", status_code=202)
def command(
    body: CommandIn, rt: RtDep, db: DbDep,
    x_actor: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    actor = decode_actor(x_actor)

    def deny(status: int, reason: str) -> HTTPException:
        write_audit(db, "line-api", actor or "anonymous", "line.command.denied", body.command,
                    {**body.model_dump(), "reason": reason})
        db.commit()
        return HTTPException(status, reason)

    if not actor:
        raise deny(401, "요청자(X-Actor)가 필요합니다.")
    if not body.confirm:
        raise deny(400, "확인 단계(confirm=true)가 필요합니다.")
    if rt.settings.hw_mode == "real" and not rt.settings.safety_checklist_ack:
        raise deny(403, "실장비 모드: 안전 점검표 통과(SAFETY_CHECKLIST_ACK) 전에는 "
                        "명령할 수 없습니다.")
    entry = AuditLog(service="line-api", actor=actor, action="line.command",
                     target=body.command, params=body.model_dump())
    db.add(entry)
    db.commit()
    rt.gateway.command(body.command)
    return {"accepted": True, "command": body.command, "audit_id": entry.id}


# --- 카메라 -------------------------------------------------------------------
CAMERAS = {"a": ("카메라 A (공작물 검출)", "CAM-A"), "b": ("카메라 B (예지보전 비전)", "CAM-B")}


@router.get("/cameras")
def cameras(rt: RtDep) -> list[dict[str, str]]:
    return [{"id": cid, "name": name, "equipment_code": code,
             "stream_url": f"/api/line/cameras/{cid}/stream",
             "snapshot_url": f"/api/line/cameras/{cid}/snapshot"}
            for cid, (name, code) in CAMERAS.items()]


def _jpeg(rt: RuntimeLike, cid: str) -> bytes | None:
    if cid not in CAMERAS:
        raise HTTPException(404, "카메라를 찾을 수 없습니다.")
    data: bytes | None = rt.gateway.camera_jpeg.get(cid)
    return data


@router.get("/cameras/{cid}/snapshot")
def camera_snapshot(cid: str, rt: RtDep) -> Response:
    data = _jpeg(rt, cid)
    if data is None:
        raise HTTPException(404, "아직 영상이 없습니다.")
    return Response(data, media_type="image/jpeg")


@router.get("/cameras/{cid}/stream")
async def camera_stream(cid: str, rt: RtDep, fps: float = 5.0) -> StreamingResponse:
    _jpeg(rt, cid)
    period = 1.0 / min(max(fps, 0.5), 15.0)

    async def gen() -> AsyncIterator[bytes]:
        # 경계 줄을 프레임 바로 뒤에 보냅니다. 브라우저는 다음 경계가 와야 프레임을 표시하므로,
        # 앞에 붙이면 드물게(10초) 갱신되는 카메라 B 가 다음 촬영까지 검게 보입니다.
        yield b"--frame\r\n"
        last: bytes | None = None
        while True:
            data = rt.gateway.camera_jpeg.get(cid)
            if data is not None and data is not last:
                last = data
                yield (b"Content-Type: image/jpeg\r\nContent-Length: "
                       + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n--frame\r\n")
            await asyncio.sleep(period)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


# --- 센서 --------------------------------------------------------------------
@router.get("/sensors", response_model=list[SensorValue])
def sensors(rt: RtDep) -> list[SensorValue]:
    snap: LineSnapshot = rt.gateway.snapshot()
    return snap.sensors


@router.get("/sensors/history")
def sensor_history(
    rt: RtDep, db: DbDep, equipment_code: str, metric: str, minutes: float = 10
) -> list[dict[str, Any]]:
    eq = db.scalar(select(Equipment).where(Equipment.code == equipment_code))
    if eq is None:
        raise HTTPException(404, "설비를 찾을 수 없습니다.")
    now: datetime = rt.gateway.now()
    rows = db.execute(
        select(SensorReading.ts, SensorReading.value)
        .where(SensorReading.equipment_id == eq.id, SensorReading.metric == metric,
               SensorReading.ts >= now - timedelta(minutes=min(minutes, 24 * 60)))
        .order_by(SensorReading.ts)
    ).all()
    step = max(1, len(rows) // 600)  # 최대 약 600점
    return [{"ts": ts.isoformat(), "value": v} for ts, v in rows[::step]]


# --- 시뮬레이터 ----------------------------------------------------------------
def sim_only(rt: RtDep) -> RuntimeLike:
    if rt.settings.hw_mode != "sim" or rt.sim is None:
        raise HTTPException(404, "시뮬레이션 모드가 아닙니다.")
    return rt


SimDep = Annotated[RuntimeLike, Depends(sim_only)]


class FaultIn(BaseModel):
    fault_type: Literal["imbalance", "bearing", "belt", "vacuum_leak", "pad_contamination"]
    severity: float = Field(default=0.6, ge=0.0, le=1.0)
    duration_s: float | None = Field(default=None, gt=0)
    ramp_s: float = Field(default=0.0, ge=0.0, description="> 0 이면 서서히 열화(초)")


def _fault_out(ev: FaultInjectionEvent, code: str) -> dict[str, Any]:
    return {"id": ev.id, "equipment_code": code, "fault_type": ev.fault_type,
            "severity": ev.severity, "started_at": ev.started_at.isoformat(),
            "ended_at": ev.ended_at.isoformat() if ev.ended_at else None,
            "source": ev.source, "ramp_s": ev.ramp_s, "resolved_by_mo_id": ev.resolved_by_mo_id}


@sim_router.get("/faults")
def list_faults(rt: SimDep, db: DbDep) -> list[dict[str, Any]]:
    rows = db.execute(select(FaultInjectionEvent, Equipment.code)
                      .join(Equipment, Equipment.id == FaultInjectionEvent.equipment_id)
                      .order_by(FaultInjectionEvent.id.desc()).limit(50)).all()
    return [_fault_out(ev, code) for ev, code in rows]


@sim_router.post("/faults", status_code=201)
def inject_fault(
    body: FaultIn, rt: SimDep, x_actor: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    ev = rt.inject_fault(body.fault_type, body.severity, body.duration_s, body.ramp_s)
    with session_factory()() as db:
        write_audit(db, "simulator", decode_actor(x_actor) or "anonymous", "sim.fault.inject",
                    body.fault_type, body.model_dump())
        db.commit()
        code = db.get(Equipment, ev.equipment_id)
    return _fault_out(ev, code.code if code else "")


@sim_router.get("/maintenance-plan")
def maintenance_plan(rt: SimDep) -> dict[str, Any]:
    """무작위 유지보수 포인트 설정 · 다음 발생까지 남은 시간 · 진행 중인 열화."""
    status: dict[str, Any] = rt.maintenance.status(rt.gateway.clock)
    return status


@sim_router.delete("/faults/{fault_id}")
def clear_fault(
    fault_id: int, rt: SimDep, x_actor: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    ev = rt.clear_fault(fault_id)
    if ev is None:
        raise HTTPException(404, "고장 이력을 찾을 수 없습니다.")
    with session_factory()() as db:
        actor = decode_actor(x_actor) or "anonymous"
        write_audit(db, "simulator", actor, "sim.fault.clear", str(fault_id), {})
        db.commit()
        code = db.get(Equipment, ev.equipment_id)
    return _fault_out(ev, code.code if code else "")


class IoIn(BaseModel):
    signal: Literal["estop", "door", "air", "ur_protective"]
    value: bool


@sim_router.get("/io")
def get_io(rt: SimDep) -> dict[str, bool]:
    return dict(rt.sim.io)


@sim_router.post("/io")
def set_io(body: IoIn, rt: SimDep, x_actor: Annotated[str | None, Header()] = None
           ) -> dict[str, bool]:
    """실습용 가상 하드웨어 스위치(비상정지 버튼 누름 등). 실장비 모드에는 존재하지 않습니다."""
    with session_factory()() as db:
        write_audit(db, "simulator", decode_actor(x_actor) or "anonymous", "sim.io", body.signal,
                    body.model_dump())
        db.commit()
    return rt.set_io(body.signal, body.value)
