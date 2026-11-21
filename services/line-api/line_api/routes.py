"""/api/line/* 와 /sim/* 라우트.

명령 안전 규칙(불변 원칙 2·3):
- 상위 명령(start/stop/pause/resume/reset)만 허용, 로봇 조깅·좌표 이동 API 는 없습니다.
- confirm=true(확인 단계)와 X-Actor(요청자) 필수, 모든 요청을 audit_log 에 기록합니다(거부 포함).
- HW_MODE=real 에서는 SAFETY_CHECKLIST_ACK(안전 점검표 통과일)가 없으면 명령을 거부합니다.
- 명령은 PLC 펄스 비트로만 전달되며 인터락·비상정지 판단은 PLC/하드와이어가 합니다.

설비(셀) 1~4대: 대부분의 라우트가 ?cell=n (기본 1) 을 받습니다. /factory · /ws?all=1 은 전체.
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
from factory_common.cells import MAX_CELLS, eq_code
from factory_common.db import session_factory
from factory_common.models import AuditLog, Equipment, FaultInjectionEvent, SensorReading
from factory_common.twin import CellBrief, FactorySnapshot, LineSnapshot, SensorValue

router = APIRouter(prefix="/api/line", tags=["line"])
sim_router = APIRouter(prefix="/sim", tags=["simulator"])


class RuntimeLike(Protocol):
    settings: Any
    cfg: Any
    gateway: Any
    sim: Any
    maintenance: Any
    cells: dict[int, Any]
    cell_count: int

    def cell(self, no: int) -> Any: ...
    def briefs(self) -> list[CellBrief]: ...
    def set_cell_count(self, count: int) -> list[CellBrief]: ...
    def factory_snapshot(self) -> FactorySnapshot: ...
    pending_faults: list[Any]

    def inject_fault(self, fault_type: str, severity: float, duration_s: float | None,
                     ramp_s: float = 0.0, start_severity: float = 0.0, source: str = "manual",
                     cell: int = 1, blind: bool = False) -> Any: ...
    def schedule_random_fault(self, cell: int | None, role: str | None, blind: bool,
                              window_s: tuple[float, float], requested_by: str) -> Any: ...
    def clear_fault(self, fault_id: int) -> Any: ...
    def set_io(self, signal: str, value: bool, cell: int = 1) -> dict[str, bool]: ...


def get_runtime(request: Request) -> RuntimeLike:
    rt: RuntimeLike | None = getattr(request.app.state, "runtime", None)
    if rt is None:
        raise HTTPException(503, "라인 런타임이 실행 중이 아닙니다.")
    return rt


RtDep = Annotated[RuntimeLike, Depends(get_runtime)]


def cell_of(rt: RuntimeLike, cell: int) -> Any:
    try:
        return rt.cell(cell)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0])) from exc


# --- 상태 --------------------------------------------------------------------
@router.get("/state", response_model=LineSnapshot)
def state(rt: RtDep, cell: int = 1) -> LineSnapshot:
    snap: LineSnapshot = cell_of(rt, cell).gateway.snapshot()
    return snap


@router.get("/factory", response_model=FactorySnapshot)
def factory(rt: RtDep) -> FactorySnapshot:
    """사용 중인 설비 전부의 스냅샷."""
    return rt.factory_snapshot()


@router.get("/cells", response_model=list[CellBrief])
def cells(rt: RtDep) -> list[CellBrief]:
    return rt.briefs()


class CellCountIn(BaseModel):
    count: int = Field(ge=1, le=MAX_CELLS)
    confirm: bool = Field(default=False, description="화면의 확인 대화상자를 거친 경우 true")


@router.put("/cells", response_model=list[CellBrief])
def set_cells(body: CellCountIn, rt: RtDep, db: DbDep,
              x_actor: Annotated[str | None, Header()] = None) -> list[CellBrief]:
    """사용할 설비 수(1~4) 변경. 줄일 때 운전 중인 설비가 있으면 409."""
    actor = decode_actor(x_actor)
    if not actor:
        raise HTTPException(401, "요청자(X-Actor)가 필요합니다.")
    if not body.confirm:
        raise HTTPException(400, "확인 단계(confirm=true)가 필요합니다.")
    try:
        out = rt.set_cell_count(body.count)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    write_audit(db, "line-api", actor, "line.cells", str(body.count), body.model_dump())
    db.commit()
    return out


@router.get("/config")
def config(rt: RtDep) -> dict[str, Any]:
    """설비 1대 기준 치수 · 좌표(셀 로컬). 설비가 여러 대면 화면이 자동 배치합니다."""
    data: dict[str, Any] = {**rt.cfg.data, "max_cells": MAX_CELLS}
    return data


@router.websocket("/ws")
async def ws(websocket: WebSocket, hz: float = 10.0, cell: int = 1, all: bool = False) -> None:
    """all=1 이면 FactorySnapshot(설비 전부), 아니면 설비 #cell 의 LineSnapshot."""
    rt: RuntimeLike | None = getattr(websocket.app.state, "runtime", None)
    await websocket.accept()
    if rt is None:
        await websocket.close(code=1011)
        return
    period = 1.0 / min(max(hz, 1.0), 30.0)
    try:
        while True:
            if all:
                text = rt.factory_snapshot().model_dump_json()
            else:
                c = rt.cells.get(cell)
                if c is None:
                    await websocket.close(code=1008)
                    return
                text = c.gateway.snapshot().model_dump_json()
            await websocket.send_text(text)
            await asyncio.sleep(period)
    except (WebSocketDisconnect, RuntimeError):
        return


@router.get("/events")
def events(rt: RtDep, limit: int = 50, cell: int | None = None) -> list[dict[str, Any]]:
    """설비 이벤트(최신순). cell 을 안 주면 모든 설비를 합쳐 시각순."""
    n = min(max(limit, 1), 300)
    if cell is not None:
        return list(cell_of(rt, cell).gateway.events)[:n]
    merged = [{**e, "cell_no": no} for no, c in rt.cells.items() for e in list(c.gateway.events)]
    return sorted(merged, key=lambda e: e["ts"], reverse=True)[:n]


# --- 상위 명령 ----------------------------------------------------------------
class CommandIn(BaseModel):
    command: Literal["start", "stop", "pause", "resume", "reset"]
    confirm: bool = Field(default=False, description="화면의 확인 대화상자를 거친 경우 true")
    cell: int = Field(default=1, ge=0, le=MAX_CELLS, description="설비 번호, 0 = 사용 중인 전체")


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
    targets = list(rt.cells.values()) if body.cell == 0 else [cell_of(rt, body.cell)]
    entry = AuditLog(service="line-api", actor=actor, action="line.command",
                     target=body.command, params=body.model_dump())
    db.add(entry)
    db.commit()
    for c in targets:
        c.gateway.command(body.command)
    return {"accepted": True, "command": body.command, "cells": [c.no for c in targets],
            "audit_id": entry.id}


# --- 카메라 -------------------------------------------------------------------
CAMERAS = {"a": ("카메라 A (공작물 검출)", "CAMA"), "b": ("카메라 B (예지보전 비전)", "CAMB")}


@router.get("/cameras")
def cameras(rt: RtDep, cell: int = 1) -> list[dict[str, str]]:
    cell_of(rt, cell)
    return [{"id": cid, "name": f"{name} #{cell}", "equipment_code": eq_code(role, cell),
             "stream_url": f"/api/line/cameras/{cid}/stream?cell={cell}",
             "snapshot_url": f"/api/line/cameras/{cid}/snapshot?cell={cell}"}
            for cid, (name, role) in CAMERAS.items()]


def _jpeg(rt: RuntimeLike, cid: str, cell: int = 1) -> bytes | None:
    if cid not in CAMERAS:
        raise HTTPException(404, "카메라를 찾을 수 없습니다.")
    data: bytes | None = cell_of(rt, cell).gateway.camera_jpeg.get(cid)
    return data


@router.get("/cameras/{cid}/snapshot")
def camera_snapshot(cid: str, rt: RtDep, cell: int = 1) -> Response:
    data = _jpeg(rt, cid, cell)
    if data is None:
        raise HTTPException(404, "아직 영상이 없습니다.")
    return Response(data, media_type="image/jpeg")


@router.get("/cameras/{cid}/stream")
async def camera_stream(cid: str, rt: RtDep, fps: float = 5.0, cell: int = 1
                        ) -> StreamingResponse:
    _jpeg(rt, cid, cell)
    gw = cell_of(rt, cell).gateway
    period = 1.0 / min(max(fps, 0.5), 15.0)

    async def gen() -> AsyncIterator[bytes]:
        # 경계 줄을 프레임 바로 뒤에 보냅니다. 브라우저는 다음 경계가 와야 프레임을 표시하므로,
        # 앞에 붙이면 드물게(10초) 갱신되는 카메라 B 가 다음 촬영까지 검게 보입니다.
        yield b"--frame\r\n"
        last: bytes | None = None
        while True:
            data = gw.camera_jpeg.get(cid)
            if data is not None and data is not last:
                last = data
                yield (b"Content-Type: image/jpeg\r\nContent-Length: "
                       + str(len(data)).encode() + b"\r\n\r\n" + data + b"\r\n--frame\r\n")
            await asyncio.sleep(period)

    return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame")


# --- 센서 --------------------------------------------------------------------
@router.get("/sensors", response_model=list[SensorValue])
def sensors(rt: RtDep, cell: int | None = None) -> list[SensorValue]:
    """센서 현재값. cell 을 안 주면 모든 설비."""
    cells = rt.cells.values() if cell is None else [cell_of(rt, cell)]
    return [sv for c in cells for sv in c.gateway.snapshot().sensors]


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
    cell: int = Field(default=1, ge=1, le=MAX_CELLS)


def _fault_out(ev: FaultInjectionEvent, code: str, reveal: bool = False) -> dict[str, Any]:
    """블라인드 주입은 해소 전까지 유형 · 강도를 숨깁니다(reveal=True 면 공개)."""
    hidden = ev.blind and ev.ended_at is None and not reveal
    return {"id": ev.id, "equipment_code": code,
            "fault_type": None if hidden else ev.fault_type,
            "severity": None if hidden else ev.severity, "started_at": ev.started_at.isoformat(),
            "ended_at": ev.ended_at.isoformat() if ev.ended_at else None,
            "source": ev.source, "ramp_s": None if hidden else ev.ramp_s,
            "resolved_by_mo_id": ev.resolved_by_mo_id, "blind": ev.blind}


@sim_router.get("/faults")
def list_faults(rt: SimDep, db: DbDep, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.execute(select(FaultInjectionEvent, Equipment.code)
                      .join(Equipment, Equipment.id == FaultInjectionEvent.equipment_id)
                      .order_by(FaultInjectionEvent.id.desc())
                      .limit(min(max(limit, 1), 500))).all()
    return [_fault_out(ev, code) for ev, code in rows]


@sim_router.post("/faults", status_code=201)
def inject_fault(
    body: FaultIn, rt: SimDep, x_actor: Annotated[str | None, Header()] = None
) -> dict[str, Any]:
    cell_of(rt, body.cell)
    ev = rt.inject_fault(body.fault_type, body.severity, body.duration_s, body.ramp_s,
                         cell=body.cell)
    with session_factory()() as db:
        write_audit(db, "simulator", decode_actor(x_actor) or "anonymous", "sim.fault.inject",
                    body.fault_type, body.model_dump())
        db.commit()
        code = db.get(Equipment, ev.equipment_id)
    return _fault_out(ev, code.code if code else "")


class RandomFaultIn(BaseModel):
    """무작위 고장: 설비 · 대상만 고르고 유형 · 강도 · 진행 · 시각은 서버가 무작위(블라인드)."""

    cell: int | None = Field(default=None, ge=1, le=MAX_CELLS, description="없으면 무작위 설비")
    target: Literal["CONV", "DELTA"] | None = Field(default=None, description="없으면 무작위")
    blind: bool = True
    window_s: tuple[float, float] = Field(default=(5.0, 120.0),
                                          description="발생 시각 범위(지금부터 초)")


@sim_router.post("/faults/random", status_code=202)
def random_fault(body: RandomFaultIn, rt: SimDep, db: DbDep,
                 x_actor: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    actor = decode_actor(x_actor) or "anonymous"
    if body.cell is not None:
        cell_of(rt, body.cell)
    lo, hi = body.window_s
    if not 0 <= lo <= hi <= 3600:
        raise HTTPException(422, "발생 시각 범위는 0 ≤ 최소 ≤ 최대 ≤ 3600 초입니다.")
    pf = rt.schedule_random_fault(body.cell, body.target, body.blind, (lo, hi), actor)
    # 감사 로그에는 요청 내용만(무작위로 정해진 값은 블라인드라 남기지 않음 — 공개 시 기록)
    write_audit(db, "simulator", actor, "sim.fault.random", pf.request_id,
                body.model_dump(mode="json"))
    db.commit()
    where = f"설비 #{pf.cell}" if body.cell is not None or not body.blind else "어느 설비"
    return {"request_id": pf.request_id, "blind": pf.blind,
            "cell": pf.cell if (body.cell is not None or not pf.blind) else None,
            "message": f"{where}에 {lo:.0f}~{hi:.0f}초 안에 무작위 고장이 발생합니다."
            + (" 내용은 정비로 해소하거나 공개하기 전까지 숨겨집니다." if pf.blind else "")}


@sim_router.get("/faults/pending")
def pending_faults(rt: SimDep) -> dict[str, Any]:
    """예약된 무작위 고장 수(블라인드라 설비 · 내용은 알려 주지 않음)."""
    return {"count": len(rt.pending_faults)}


@sim_router.post("/faults/{fault_id}/reveal")
def reveal_fault(fault_id: int, rt: SimDep, db: DbDep,
                 x_actor: Annotated[str | None, Header()] = None) -> dict[str, Any]:
    """블라인드 고장 내용 공개(교수자 확인용 · 감사 기록)."""
    ev = db.get(FaultInjectionEvent, fault_id)
    if ev is None:
        raise HTTPException(404, "고장 이력을 찾을 수 없습니다.")
    ev.blind = False
    write_audit(db, "simulator", decode_actor(x_actor) or "anonymous", "sim.fault.reveal",
                str(fault_id), {"fault_type": ev.fault_type, "severity": ev.severity})
    db.commit()
    code = db.get(Equipment, ev.equipment_id)
    return _fault_out(ev, code.code if code else "", reveal=True)


@sim_router.get("/maintenance-plan")
def maintenance_plan(rt: SimDep, cell: int = 1) -> dict[str, Any]:
    """무작위 유지보수 포인트 설정 · 다음 발생까지 남은 시간 · 진행 중인 열화(설비별)."""
    c = cell_of(rt, cell)
    status: dict[str, Any] = c.maintenance.status(c.gateway.clock)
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
    cell: int = Field(default=1, ge=1, le=MAX_CELLS)


@sim_router.get("/io")
def get_io(rt: SimDep, cell: int = 1) -> dict[str, bool]:
    return dict(cell_of(rt, cell).sim.io)


@sim_router.post("/io")
def set_io(body: IoIn, rt: SimDep, x_actor: Annotated[str | None, Header()] = None
           ) -> dict[str, bool]:
    """실습용 가상 하드웨어 스위치(비상정지 버튼 누름 등). 실장비 모드에는 존재하지 않습니다."""
    with session_factory()() as db:
        write_audit(db, "simulator", decode_actor(x_actor) or "anonymous", "sim.io", body.signal,
                    body.model_dump())
        db.commit()
    cell_of(rt, body.cell)
    return rt.set_io(body.signal, body.value, cell=body.cell)
