"""런타임: 설비(셀) 1~4대 × [게이트웨이(시뮬레이터/실장비) + 레코더 + MES 연동 + 무작위 유지보수 포인트]
+ 공용 특징 추출 · 추론 엔진.

- start(): 실시간 스레드로 실행 (서버 운영)
- advance(seconds): 실시간과 무관하게 빠르게 진행 (테스트·학습 데이터 생성)
두 경로 모두 같은 처리 함수(_process)를 사용합니다.

설비 수는 set_cell_count(n) 로 바꿉니다(DB line_cell 에 저장 → 재시작해도 유지).
줄일 때 운전 중인 설비는 끌 수 없습니다(먼저 정지).
"""

import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from factory_ai.features import extract_features
from factory_ai.infer import PdmEngine
from factory_ai.train import auto_bootstrap
from factory_app.maintenance_sim import MaintenanceScheduler, PlannedPoint
from factory_app.mes_link import HttpLike, MesLink
from factory_app.recorder import Recorder
from factory_common.bus import EventBus, create_bus, topic
from factory_common.cells import (
    FAULT_ROLE,
    MAX_CELLS,
    PDM_ROLES,
    cell_config,
    cell_of,
    eq_code,
    fault_equipment,
)
from factory_common.db import session_factory
from factory_common.enums import MaintenanceStatus
from factory_common.equipment import ensure_equipment
from factory_common.lineconfig import LineConfig, load_line_config, load_plc_map
from factory_common.models import (
    FaultInjectionEvent,
    Item,
    LineCell,
    MaintenanceOrder,
    PdmAlert,
    WorkOrder,
)
from factory_common.objstore import ObjectStore, create_object_store
from factory_common.settings import Settings, get_settings
from factory_common.twin import CellBrief, FactorySnapshot, PdmState
from factory_edge.factory import build_gateway
from factory_edge.gateway import Gateway


@dataclass
class PendingFault:
    """무작위 고장 예약(블라인드): 언제 · 무엇이 · 얼마나는 서버만 알고 화면에는 숨깁니다."""

    request_id: str
    cell: int
    fault_type: str
    severity: float
    ramp_s: float
    due_clock: float  # 런타임 시각(초)
    blind: bool
    requested_by: str


@dataclass
class Cell:
    """설비 1대(작업대 1개)의 실행 단위."""

    no: int
    cfg: LineConfig
    gateway: Gateway
    recorder: Recorder
    mes: MesLink
    maintenance: MaintenanceScheduler
    cleanup: list[Any] = field(default_factory=list)
    fault_ids: dict[int, int] = field(default_factory=dict)  # DB fault id → sim fault id

    @property
    def sim(self) -> Any:
        return self.gateway.hw.sim

    def brief(self) -> CellBrief:
        snap = self.gateway.snapshot()
        return CellBrief(cell_no=self.no, line_id=self.cfg.line_id, active=True,
                         state=snap.line.state, product=snap.product,
                         work_order_no=self.mes.current_work_order)


class Runtime:
    def __init__(
        self, peer: HttpLike, settings: Settings | None = None, cfg: LineConfig | None = None,
        bus: EventBus | None = None, store: ObjectStore | None = None,
        origin: datetime | None = None, cell_count: int | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.cfg = cfg or load_line_config()
        self.peer = peer
        self.bus = bus or create_bus(self.settings.mqtt_url)
        self.store = store or create_object_store()
        self.origin = origin or datetime.now(UTC)
        pdm = self.cfg["pdm"]
        self.engine = PdmEngine(self.store, warn_consecutive=pdm["warn_consecutive"],
                                critical_consecutive=pdm["critical_consecutive"])
        self.engine.on_alert.append(self._on_alert)
        self.engine.on_level.append(self._on_level)
        self._requested_mo: set[int] = set()
        self._pdm_state = PdmState()
        self._timers = {"flush": 0.0, "feature": 0.0, "autotrain": 0.0}
        self.pending_faults: list[PendingFault] = []
        self._rng = random.SystemRandom()  # 시드 없는 난수: 실습생이 예측할 수 없게
        self._clock = 0.0  # 런타임 시각(초) — 나중에 추가한 설비도 같은 시각 기준
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = False
        self.dt = 1.0 / float(self.cfg["tick_hz"])
        self.lock = threading.RLock()  # run_ai(잠금 안) → 정비 해소 처리가 다시 잡음
        self.cells: dict[int, Cell] = {}
        with session_factory()() as db:
            ensure_equipment(db)
            # 시작 전에 이미 완료된 정비 오더는 열화 해소 대상이 아님
            self._seen_mo: set[int] = set(db.scalars(select(MaintenanceOrder.id).where(
                MaintenanceOrder.status == MaintenanceStatus.CLOSED)))
            saved = [c.cell_no for c in db.scalars(select(LineCell).where(LineCell.active))]
        default = int(self.cfg.get("cells.default_count", 1))
        count = cell_count or (max(saved) if saved else default)
        self._apply_count(max(1, min(MAX_CELLS, count)), persist=cell_count is not None)

    # --- 설비(셀) 구성 ------------------------------------------------------------
    @property
    def max_cells(self) -> int:
        return MAX_CELLS

    @property
    def cell_count(self) -> int:
        return len(self.cells)

    def cell(self, no: int) -> Cell:
        if no not in self.cells:
            raise KeyError(f"설비 #{no} 는 사용 중이 아닙니다(현재 {self.cell_count}대).")
        return self.cells[no]

    def _make_cell(self, no: int) -> Cell:
        cfg = cell_config(self.cfg, no)
        gateway, cleanup = build_gateway(cfg, load_plc_map(), self.bus, self.settings,
                                         origin=self.now())
        def clock() -> float:
            return gateway.clock

        def inject(point: PlannedPoint) -> int:
            return self._inject_planned(no, point)

        def pdm() -> PdmState:
            return self._cell_pdm(no)

        def line_state() -> str:
            return str(gateway.snapshot().line.state)

        mes = MesLink(cfg, self.peer, notify=gateway.add_event, on_product=gateway.set_product,
                      clock=clock, command=gateway.command, line_state=line_state)
        last_item = self._last_product(no)
        if last_item:  # 재시작해도 설비의 마지막 품목(색) 셋업 유지
            gateway.set_product(last_item)
            mes.current_item = last_item
        self.bus.subscribe(topic(cfg.line_id, "line", "event"), mes.on_event)
        seed = None if self.settings.sim_seed is None else self.settings.sim_seed + no
        cell = Cell(no=no, cfg=cfg, gateway=gateway,
                    recorder=Recorder(self.bus, self.store, cfg.line_id, cell=no), mes=mes,
                    maintenance=MaintenanceScheduler.from_config(cfg, inject, seed=seed),
                    cleanup=cleanup)
        gateway.pdm_provider = pdm
        if self.settings.sim_autostart and gateway.hw.sim is not None:
            gateway.tick(self.dt)
            gateway.command("start")
        if self._started:
            mes.start()
        return cell

    def _apply_count(self, count: int, persist: bool) -> None:
        for no in range(1, count + 1):
            if no not in self.cells:
                self.cells[no] = self._make_cell(no)
        for no in sorted(self.cells, reverse=True):
            if no > count:
                self._drop_cell(self.cells.pop(no))
        if persist:
            with session_factory()() as db:
                for no in range(1, MAX_CELLS + 1):
                    row = db.get(LineCell, no) or LineCell(cell_no=no)
                    row.active = no <= count
                    db.add(row)
                db.commit()

    @staticmethod
    def _last_product(cell_no: int) -> str | None:
        """설비의 마지막(진행 중 우선) 작업지시 품목."""
        with session_factory()() as db:
            wo = db.scalar(select(WorkOrder).where(WorkOrder.cell_no == cell_no,
                                                   WorkOrder.started_at.is_not(None))
                           .order_by((WorkOrder.status == "RUNNING").desc(),
                                     WorkOrder.started_at.desc()).limit(1))
            item = db.get(Item, wo.item_id) if wo is not None else None
            return item.code if item is not None else None

    def _drop_cell(self, cell: Cell) -> None:
        cell.mes.stop()
        cell.recorder.flush()
        for role in ("LINE", "CONV", "DELTA", "UR3"):  # MES 설비 상태: 사용 안 함(간트 차트 표시)
            try:
                self.peer.post(f"/api/mes/equipment/{cell.mes.codes[role]}/state",
                               headers={"X-Actor": "line-gateway"},
                               json={"state": "OFF", "reason": f"설비 #{cell.no} 사용 중지"})
            except Exception:  # noqa: BLE001 - 연결 실패해도 설비 수 변경은 진행
                break
        for item in cell.cleanup:
            item.close() if hasattr(item, "close") else item.stop()
        self.bus.publish(topic(cell.cfg.line_id, "line", "event"), {
            "ts": self.now().isoformat(), "type": "STATE", "equipment_code": cell.mes.line_code,
            "message": f"설비 #{cell.no} 사용 중지", "state": "OFF"})

    def set_cell_count(self, count: int) -> list[CellBrief]:
        """사용할 설비 수(1~4). 줄일 때 운전 중(RUNNING · PAUSED)인 설비가 있으면 ValueError."""
        if not 1 <= count <= MAX_CELLS:
            raise ValueError(f"설비 수는 1~{MAX_CELLS} 대입니다.")
        with self.lock:
            busy = [c.no for c in self.cells.values() if c.no > count and
                    c.gateway.snapshot().line.state in ("RUNNING", "PAUSED")]
            if busy:
                raise ValueError(f"운전 중인 설비(#{', #'.join(map(str, busy))})는 먼저 정지하세요.")
            self._apply_count(count, persist=True)
        return self.briefs()

    def briefs(self) -> list[CellBrief]:
        active = [c.brief() for c in self.cells.values()]
        return active + [CellBrief(cell_no=n, line_id=cell_config(self.cfg, n).line_id,
                                   active=False, state="IDLE")
                         for n in range(1, MAX_CELLS + 1) if n not in self.cells]

    def factory_snapshot(self) -> FactorySnapshot:
        return FactorySnapshot(ts=self.now(), cell_count=self.cell_count, max_cells=MAX_CELLS,
                               cells=[c.gateway.snapshot() for c in self.cells.values()])

    # --- 하위 호환(설비 #1) -------------------------------------------------------
    @property
    def gateway(self) -> Gateway:
        return self.cells[1].gateway

    @property
    def sim(self) -> Any:
        return self.cells[1].sim

    @property
    def mes(self) -> MesLink:
        return self.cells[1].mes

    @property
    def maintenance(self) -> MaintenanceScheduler:
        return self.cells[1].maintenance

    @property
    def fault_ids(self) -> dict[int, int]:
        return {k: v for c in self.cells.values() for k, v in c.fault_ids.items()}

    def now(self) -> datetime:
        return self.origin + timedelta(seconds=self._clock)

    # --- 처리 -----------------------------------------------------------------
    def _on_alert(self, alert: PdmAlert, code: str) -> None:
        cell = self.cells.get(cell_of(code) or 1)
        if cell is None:
            return
        cell.gateway.add_event("PDM", code, alert.message)
        self.bus.publish(topic(cell.cfg.line_id, "pdm", "alert"), {
            "id": alert.id, "equipment_code": code, "level": alert.level,
            "message": alert.message, "evidence": alert.evidence})
        if alert.maintenance_order_id is None and alert.id not in self._requested_mo:
            self._requested_mo.add(alert.id)
            cell.mes.request_maintenance(alert.id, code, alert.message)

    def _on_level(self, cell_no: int, level: int) -> None:
        cell = self.cells.get(cell_no)
        if cell is not None:
            cell.gateway.set_pdm_level(level)

    def _cell_pdm(self, cell_no: int) -> PdmState:
        """설비 #n 에 해당하는 예지보전 상태만(전체 상태에서 거름)."""
        st = self._pdm_state
        levels = {c: v for c, v in st.equipment_levels.items() if cell_of(c) == cell_no}
        order = {"NORMAL": 0, "WARNING": 1, "CRITICAL": 2}
        return PdmState(
            level=max(levels.values(), key=lambda v: order[v], default="NORMAL"),
            equipment_levels=levels,
            alerts=[a for a in st.alerts if cell_of(a.equipment_code) == cell_no])

    def _inject_planned(self, cell_no: int, point: PlannedPoint) -> int:
        ev = self.inject_fault(point.fault_type, point.severity, None, ramp_s=point.ramp_s,
                               start_severity=point.start_severity, source="scheduled",
                               cell=cell_no)
        return ev.id

    def _process(self, dt: float, sync_mes: bool) -> None:
        cells = list(self.cells.values())
        for c in cells:
            if c.sim is not None:
                c.maintenance.tick(c.gateway.clock)
        self._fire_pending_faults()
        with self.lock:
            self._clock += dt
            for c in cells:
                c.gateway.tick(dt)
                c.gateway.work_order_no = c.mes.current_work_order
            for k in self._timers:
                self._timers[k] += dt
            if self._timers["flush"] >= 1.0:
                self._timers["flush"] = 0.0
                for c in cells:
                    c.recorder.flush()
            if self._timers["feature"] >= float(self.cfg["pdm"]["feature_window_s"]):
                self._timers["feature"] = 0.0
                for c in cells:
                    c.recorder.flush()
                self.run_ai()
        if sync_mes:
            for c in cells:
                c.mes.drain()

    def run_ai(self) -> None:
        with session_factory()() as db:
            extract_features(db, self.store, self.cfg.line_id, self.now(),
                             float(self.cfg["pdm"]["feature_window_s"]))
            if self.cfg.get("pdm.auto_train", True) and \
                    self._timers["autotrain"] >= float(self.cfg.get("pdm.auto_train_check_s", 60)):
                self._timers["autotrain"] = 0.0
                codes = [eq_code(r, n) for n in self.cells for r in PDM_ROLES]
                for code in auto_bootstrap(db, self.store, self.now(), codes, min_normal=int(
                        self.cfg.get("pdm.auto_train_min_windows", 120))):
                    c = self.cells.get(cell_of(code) or 1)
                    if c is not None:
                        c.gateway.add_event("PDM", code, f"예지보전 모델 자동 학습 · 운영 등록: {code}")
            self.engine.run(db)
            self._pdm_state = self.engine.pdm_state(db)
        if self.sim is not None and self.maintenance.conf["resolve_on_maintenance"]:
            self.resolve_by_maintenance()

    def resolve_by_maintenance(self) -> list[int]:
        """새로 완료(CLOSED)된 정비 오더의 설비에서 진행 중인 열화를 끝냅니다(= 정비 수행)."""
        now = self.now()
        cleared: list[tuple[int, int, str]] = []
        with session_factory()() as db:
            done = db.scalars(select(MaintenanceOrder).where(
                MaintenanceOrder.status == MaintenanceStatus.CLOSED)).all()
            for mo in done:
                if mo.id in self._seen_mo:
                    continue
                self._seen_mo.add(mo.id)
                faults = db.scalars(select(FaultInjectionEvent).where(
                    FaultInjectionEvent.equipment_id == mo.equipment_id,
                    FaultInjectionEvent.started_at <= now)).all()
                for ev in faults:
                    if ev.ended_at is not None and ev.ended_at.replace(tzinfo=UTC) <= now:
                        continue
                    ev.ended_at = now
                    ev.resolved_by_mo_id = mo.id
                    cleared.append((ev.id, mo.id, mo.mo_no))
            db.commit()
        for fault_id, mo_id, mo_no in cleared:
            for c in self.cells.values():
                if fault_id in c.fault_ids:
                    with self.lock:
                        c.sim.clear_fault(c.fault_ids[fault_id])
                    c.maintenance.resolved(fault_id)
                    c.gateway.add_event("MAINT", c.mes.line_code,
                                        f"정비 완료({mo_no}) → 열화 해소: 고장 이력 {fault_id}")
            _ = mo_id
        return [f for f, _, _ in cleared]

    def advance(self, seconds: float) -> None:
        """시뮬레이션 시간을 seconds 만큼 빠르게 진행합니다(MES 연동은 동기 처리)."""
        for _ in range(round(seconds / self.dt)):
            self._process(self.dt, sync_mes=True)
        for c in self.cells.values():
            c.recorder.flush()
            c.mes.drain()

    def start(self) -> None:
        self._started = True
        for c in self.cells.values():
            c.mes.start()

        def loop() -> None:
            nxt = time.perf_counter()
            while not self._stop.is_set():
                try:
                    self._process(self.dt, sync_mes=False)
                except Exception as exc:  # 루프는 계속 돌고 이벤트로 남깁니다.
                    self.gateway.add_event("ALARM", self.mes.line_code, f"런타임 오류: {exc}")
                nxt += self.dt
                delay = nxt - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                elif delay < -1.0:
                    # 크게 밀렸을 때만(디버거 · 일시 과부하) 일정을 다시 잡습니다. 조금 늦은 것은
                    # 다음 틱을 바로 돌려 따라잡습니다 — Windows sleep 해상도(약 15 ms)로 매번
                    # 조금씩 늦어 시뮬레이션 시각이 실시간보다 20% 가량 느려지던 문제 수정.
                    # 건너뛴 만큼 기준 시각을 옮겨 시뮬레이션 시각 = 실제 시각을 유지합니다
                    # (그렇지 않으면 화면에 '수신 지연'이 계속 남음).
                    with self.lock:
                        self.origin += timedelta(seconds=-delay)
                    nxt = time.perf_counter()

        self._thread = threading.Thread(target=loop, name="line-runtime", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        for c in self.cells.values():
            c.mes.stop()
            c.recorder.flush()
            for item in c.cleanup:
                item.close() if hasattr(item, "close") else item.stop()
        self.bus.close()

    # --- 고장 주입 (sim 전용) ------------------------------------------------------
    def inject_fault(self, fault_type: str, severity: float, duration_s: float | None,
                     ramp_s: float = 0.0, start_severity: float = 0.0, source: str = "manual",
                     cell: int = 1, blind: bool = False) -> FaultInjectionEvent:
        c = self.cell(cell)
        if c.sim is None:
            raise RuntimeError("시뮬레이션 모드에서만 고장을 주입할 수 있습니다.")
        with self.lock:
            sim_fault = c.sim.inject_fault(fault_type, severity, duration_s, ramp_s,
                                           start_severity)
            started = c.gateway.now()
        code = fault_equipment(fault_type, cell)
        with session_factory()() as db:
            eq_ids = ensure_equipment(db)
            ev = FaultInjectionEvent(
                equipment_id=eq_ids[code], fault_type=fault_type,
                severity=sim_fault.severity, started_at=started,
                ended_at=None if duration_s is None else started + timedelta(seconds=duration_s),
                source=source, ramp_s=ramp_s or None,
                start_severity=start_severity if ramp_s else None, blind=blind,
            )
            db.add(ev)
            db.commit()
        c.fault_ids[ev.id] = sim_fault.id
        if blind:
            c.gateway.add_event("ALARM", c.mes.line_code,
                                f"[시뮬] 설비 #{cell} 에 무작위 고장이 주입되었습니다(내용 비공개)")
        else:
            what = "유지보수 포인트(무작위 열화)" if source == "scheduled" else "고장 주입"
            ramp = f", {ramp_s / 60:.0f}분에 걸쳐 진행" if ramp_s else ""
            c.gateway.add_event("ALARM", code, f"[시뮬] {what}: {fault_type} "
                                f"(강도 {sim_fault.severity:.2f}{ramp})")
        return ev

    def schedule_random_fault(self, cell: int | None = None, role: str | None = None,
                              blind: bool = True, window_s: tuple[float, float] = (5.0, 120.0),
                              requested_by: str = "anonymous") -> PendingFault:
        """무작위 고장 예약: 설비(없으면 무작위) · 대상(컨베이어/델타, 없으면 무작위)만 정하고
        유형 · 강도 · 진행 속도 · 발생 시각은 시드 없는 난수로 정합니다(블라인드)."""
        if self.sim is None:
            raise RuntimeError("시뮬레이션 모드에서만 고장을 주입할 수 있습니다.")
        if cell is not None:
            self.cell(cell)
        if role is not None and role not in PDM_ROLES:
            raise ValueError(f"고장 대상은 {', '.join(PDM_ROLES)} 중 하나입니다.")
        rng = self._rng
        target_cell = cell if cell is not None else rng.choice(sorted(self.cells))
        types = [ft for ft, r in FAULT_ROLE.items() if role is None or r == role]
        lo, hi = window_s
        pf = PendingFault(
            request_id=uuid.uuid4().hex[:12], cell=target_cell, fault_type=rng.choice(types),
            severity=round(rng.uniform(0.45, 0.95), 3),
            ramp_s=0.0 if rng.random() < 0.35 else round(rng.uniform(30.0, 600.0), 1),
            due_clock=self._clock + rng.uniform(max(0.0, lo), max(lo, hi)), blind=blind,
            requested_by=requested_by)
        with self.lock:
            self.pending_faults.append(pf)
        return pf

    def _fire_pending_faults(self) -> None:
        due = [p for p in self.pending_faults if p.due_clock <= self._clock]
        if not due:
            return
        with self.lock:
            self.pending_faults = [p for p in self.pending_faults if p.due_clock > self._clock]
        for p in due:
            if p.cell not in self.cells:  # 그 사이 설비가 꺼졌으면 취소
                continue
            self.inject_fault(p.fault_type, p.severity, None, ramp_s=p.ramp_s,
                              start_severity=0.05 if p.ramp_s else 0.0, source="random",
                              cell=p.cell, blind=p.blind)

    def clear_fault(self, fault_id: int) -> FaultInjectionEvent | None:
        with session_factory()() as db:
            ev = db.get(FaultInjectionEvent, fault_id)
            if ev is None:
                return None
            now = self.now()
            if ev.ended_at is None or ev.ended_at.replace(tzinfo=UTC) > now:
                ev.ended_at = now
                db.commit()
        for c in self.cells.values():
            if c.sim is not None and fault_id in c.fault_ids:
                with self.lock:
                    c.sim.clear_fault(c.fault_ids[fault_id])
                c.maintenance.resolved(fault_id)
        return ev

    def set_io(self, signal: str, value: bool, cell: int = 1) -> dict[str, bool]:
        c = self.cell(cell)
        if c.sim is None:
            raise RuntimeError("시뮬레이션 모드 전용입니다.")
        if signal not in c.sim.io:
            raise ValueError(f"알 수 없는 신호: {signal}")
        with self.lock:
            c.sim.io[signal] = value
        c.gateway.add_event("ALARM" if value is False or signal == "ur_protective" else
                            "COMMAND", c.mes.line_code,
                            f"[시뮬] 가상 스위치 {signal} = {value}")
        return dict(c.sim.io)

    @property
    def pdm_state(self) -> PdmState:
        return self._pdm_state

    def refresh_pdm_state(self) -> None:
        with session_factory()() as db:
            self._pdm_state = self.engine.pdm_state(db)
