"""런타임: 게이트웨이(시뮬레이터/실장비) + 레코더 + 특징 추출 + 추론 엔진 + MES 연동.

- start(): 실시간 스레드로 실행 (서버 운영)
- advance(seconds): 실시간과 무관하게 빠르게 진행 (테스트·학습 데이터 생성)
두 경로 모두 같은 처리 함수(_process)를 사용합니다.
"""

import threading
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from factory_ai.features import extract_features
from factory_ai.infer import PdmEngine
from factory_app.maintenance_sim import MaintenanceScheduler, PlannedPoint
from factory_app.mes_link import HttpLike, MesLink
from factory_app.recorder import Recorder
from factory_common.bus import EventBus, create_bus, topic
from factory_common.db import session_factory
from factory_common.enums import MaintenanceStatus
from factory_common.equipment import FAULT_EQUIPMENT, ensure_equipment
from factory_common.lineconfig import LineConfig, load_line_config, load_plc_map
from factory_common.models import FaultInjectionEvent, MaintenanceOrder, PdmAlert
from factory_common.objstore import ObjectStore, create_object_store
from factory_common.settings import Settings, get_settings
from factory_common.twin import PdmState
from factory_edge.factory import build_gateway


class Runtime:
    def __init__(
        self, peer: HttpLike, settings: Settings | None = None, cfg: LineConfig | None = None,
        bus: EventBus | None = None, store: ObjectStore | None = None,
        origin: datetime | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.cfg = cfg or load_line_config()
        self.bus = bus or create_bus(self.settings.mqtt_url)
        self.store = store or create_object_store()
        self.gateway, self._cleanup = build_gateway(
            self.cfg, load_plc_map(), self.bus, self.settings, origin=origin)
        self.sim = self.gateway.hw.sim
        self.recorder = Recorder(self.bus, self.store, self.cfg.line_id)
        pdm = self.cfg["pdm"]
        self.engine = PdmEngine(self.store, warn_consecutive=pdm["warn_consecutive"],
                                critical_consecutive=pdm["critical_consecutive"])
        self.mes = MesLink(self.cfg, peer, notify=self.gateway.add_event)
        self.bus.subscribe(topic(self.cfg.line_id, "line", "event"), self.mes.on_event)
        self.engine.on_alert.append(self._on_alert)
        self.engine.on_level.append(self.gateway.set_pdm_level)
        self._requested_mo: set[int] = set()
        self._pdm_state = PdmState()
        self.gateway.pdm_provider = lambda: self._pdm_state
        self.fault_ids: dict[int, int] = {}  # DB fault id → sim fault id
        self._timers = {"flush": 0.0, "feature": 0.0}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.dt = 1.0 / float(self.cfg["tick_hz"])
        self.lock = threading.RLock()  # run_ai(잠금 안) → 정비 해소 처리가 다시 잡음
        with session_factory()() as db:
            ensure_equipment(db, self.cfg.line_id)
            # 시작 전에 이미 완료된 정비 오더는 열화 해소 대상이 아님
            self._seen_mo: set[int] = set(db.scalars(select(MaintenanceOrder.id).where(
                MaintenanceOrder.status == MaintenanceStatus.CLOSED)))
        # 무작위 유지보수 포인트(sim 전용, config/line.yaml maintenance_sim)
        self.maintenance = MaintenanceScheduler.from_config(
            self.cfg, self._inject_planned, seed=self.settings.sim_seed)
        if self.settings.sim_autostart and self.sim is not None:
            self.gateway.tick(self.dt)
            self.gateway.command("start")

    # --- 처리 -----------------------------------------------------------------
    def _on_alert(self, alert: PdmAlert, code: str) -> None:
        self.gateway.add_event("PDM", code, alert.message)
        self.bus.publish(topic(self.cfg.line_id, "pdm", "alert"), {
            "id": alert.id, "equipment_code": code, "level": alert.level,
            "message": alert.message, "evidence": alert.evidence})
        if alert.maintenance_order_id is None and alert.id not in self._requested_mo:
            self._requested_mo.add(alert.id)
            self.mes.request_maintenance(alert.id, code, alert.message)

    def _inject_planned(self, point: PlannedPoint) -> int:
        ev = self.inject_fault(point.fault_type, point.severity, None, ramp_s=point.ramp_s,
                               start_severity=point.start_severity, source="scheduled")
        return ev.id

    def _process(self, dt: float, sync_mes: bool) -> None:
        if self.sim is not None:
            self.maintenance.tick(self.gateway.clock)
        with self.lock:
            self.gateway.tick(dt)
            self.gateway.work_order_no = self.mes.current_work_order
            for k in self._timers:
                self._timers[k] += dt
            if self._timers["flush"] >= 1.0:
                self._timers["flush"] = 0.0
                self.recorder.flush()
            if self._timers["feature"] >= float(self.cfg["pdm"]["feature_window_s"]):
                self._timers["feature"] = 0.0
                self.recorder.flush()
                self.run_ai()
        if sync_mes:
            self.mes.drain()

    def run_ai(self) -> None:
        with session_factory()() as db:
            extract_features(db, self.store, self.cfg.line_id, self.gateway.now(),
                             float(self.cfg["pdm"]["feature_window_s"]))
            self.engine.run(db)
            self._pdm_state = self.engine.pdm_state(db)
        if self.sim is not None and self.maintenance.conf["resolve_on_maintenance"]:
            self.resolve_by_maintenance()

    def resolve_by_maintenance(self) -> list[int]:
        """새로 완료(CLOSED)된 정비 오더의 설비에서 진행 중인 열화를 끝냅니다(= 정비 수행)."""
        now = self.gateway.now()
        cleared: list[tuple[int, int]] = []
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
                    cleared.append((ev.id, mo.id))
            db.commit()
        for fault_id, mo_id in cleared:
            if fault_id in self.fault_ids:
                with self.lock:
                    self.sim.clear_fault(self.fault_ids[fault_id])
            self.maintenance.resolved(fault_id)
            self.gateway.add_event("MAINT", "LINE-01",
                                   f"정비 완료(MO {mo_id}) → 열화 해소: 고장 이력 {fault_id}")
        return [f for f, _ in cleared]

    def advance(self, seconds: float) -> None:
        """시뮬레이션 시간을 seconds 만큼 빠르게 진행합니다(MES 연동은 동기 처리)."""
        for _ in range(round(seconds / self.dt)):
            self._process(self.dt, sync_mes=True)
        self.recorder.flush()
        self.mes.drain()

    def start(self) -> None:
        self.mes.start()

        def loop() -> None:
            nxt = time.perf_counter()
            while not self._stop.is_set():
                try:
                    self._process(self.dt, sync_mes=False)
                except Exception as exc:  # 루프는 계속 돌고 이벤트로 남깁니다.
                    self.gateway.add_event("ALARM", "LINE-01", f"런타임 오류: {exc}")
                nxt += self.dt
                delay = nxt - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                else:
                    nxt = time.perf_counter()

        self._thread = threading.Thread(target=loop, name="line-runtime", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        self.mes.stop()
        self.recorder.flush()
        for item in self._cleanup:
            item.close() if hasattr(item, "close") else item.stop()
        self.bus.close()

    # --- 고장 주입 (sim 전용) ------------------------------------------------------
    def inject_fault(self, fault_type: str, severity: float, duration_s: float | None,
                     ramp_s: float = 0.0, start_severity: float = 0.0, source: str = "manual",
                     ) -> FaultInjectionEvent:
        if self.sim is None:
            raise RuntimeError("시뮬레이션 모드에서만 고장을 주입할 수 있습니다.")
        with self.lock:
            sim_fault = self.sim.inject_fault(fault_type, severity, duration_s, ramp_s,
                                              start_severity)
            started = self.gateway.now()
        with session_factory()() as db:
            eq_ids = ensure_equipment(db, self.cfg.line_id)
            ev = FaultInjectionEvent(
                equipment_id=eq_ids[FAULT_EQUIPMENT[fault_type]], fault_type=fault_type,
                severity=sim_fault.severity, started_at=started,
                ended_at=None if duration_s is None else started + timedelta(seconds=duration_s),
                source=source, ramp_s=ramp_s or None,
                start_severity=start_severity if ramp_s else None,
            )
            db.add(ev)
            db.commit()
        self.fault_ids[ev.id] = sim_fault.id
        what = "유지보수 포인트(무작위 열화)" if source == "scheduled" else "고장 주입"
        ramp = f", {ramp_s / 60:.0f}분에 걸쳐 진행" if ramp_s else ""
        self.gateway.add_event("ALARM", FAULT_EQUIPMENT[fault_type],
                               f"[시뮬] {what}: {fault_type} (강도 {sim_fault.severity:.2f}{ramp})")
        return ev

    def clear_fault(self, fault_id: int) -> FaultInjectionEvent | None:
        with session_factory()() as db:
            ev = db.get(FaultInjectionEvent, fault_id)
            if ev is None:
                return None
            now = self.gateway.now()
            if ev.ended_at is None or ev.ended_at.replace(tzinfo=UTC) > now:
                ev.ended_at = now
                db.commit()
        if self.sim is not None and fault_id in self.fault_ids:
            with self.lock:
                self.sim.clear_fault(self.fault_ids[fault_id])
        return ev

    def set_io(self, signal: str, value: bool) -> dict[str, bool]:
        if self.sim is None:
            raise RuntimeError("시뮬레이션 모드 전용입니다.")
        if signal not in self.sim.io:
            raise ValueError(f"알 수 없는 신호: {signal}")
        with self.lock:
            self.sim.io[signal] = value
        self.gateway.add_event("ALARM" if value is False or signal == "ur_protective" else
                               "COMMAND", "LINE-01", f"[시뮬] 가상 스위치 {signal} = {value}")
        return dict(self.sim.io)

    @property
    def pdm_state(self) -> PdmState:
        return self._pdm_state

    def refresh_pdm_state(self) -> None:
        with session_factory()() as db:
            self._pdm_state = self.engine.pdm_state(db)
