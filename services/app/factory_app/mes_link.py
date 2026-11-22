"""설비(셀) 이벤트 → MES/ERP 연동 (HTTP API 경유, 서비스 경계 유지). 셀마다 하나씩 둡니다.

- 작업오더 디스패치: 이 설비에 배정된 대기 작업오더를 순서(seq)대로 시작하고, 없으면 미배정 작업오더를
  가져와 시작합니다(자동 배정). 시작한 작업오더의 품목(색)을 설비에 알려 공급 색을 바꿉니다.
- CRATE_SHIPPED: MES 실적(적재함 LOT + 박스 LOT) → 공작물 LOT 계보 → (자동 출고 설정 시) ERP 출고 확정
- STATE: MES 설비 상태 기록, ERROR 진입/해제 시 MES 알람 발생/해제
- PDM 알람: MES 정비 오더 생성(source=PDM_ALERT)
실패한 작업은 큐에 남겨 다음 주기에 다시 시도합니다(ERP/MES 쪽이 멱등 키로 중복을 막음).
"""

import queue
import threading
from collections import deque
from collections.abc import Callable
from typing import Any, Protocol

from factory_common.cells import ROLES, eq_code, piece_code
from factory_common.lineconfig import LineConfig

ACTOR = {"X-Actor": "line-gateway"}
LINE_TO_EQUIPMENT = {"RUNNING": "RUNNING", "PAUSED": "PAUSED", "ERROR": "ERROR",
                     "READY": "IDLE", "IDLE": "IDLE"}
SYNC_PERIOD_S = 2.0  # 작업오더 확인 주기(시뮬레이션 시각)


class HttpLike(Protocol):
    def get(self, url: str, **kw: Any) -> Any: ...
    def post(self, url: str, **kw: Any) -> Any: ...


class MesLink:
    def __init__(self, cfg: LineConfig, peer: HttpLike,
                 notify: Callable[[str, str, str], None] | None = None,
                 on_product: Callable[[str | None], None] | None = None,
                 clock: Callable[[], float] | None = None,
                 command: Callable[[str], None] | None = None,
                 line_state: Callable[[], str] | None = None) -> None:
        self.cfg, self.peer = cfg, peer
        self.cell = int(cfg.get("cell", 1))
        self.codes: dict[str, str] = dict(cfg.get("equipment") or
                                          {r: eq_code(r, self.cell) for r in ROLES})
        self.notify = notify or (lambda *_: None)
        self.on_product = on_product or (lambda _: None)
        self.clock = clock or (lambda: 0.0)
        # 계획 따라 운전(reporting.follow_work_orders): 작업지시가 시작되면 설비 기동,
        # 마지막 작업지시를 끝내고 할 일이 없으면 정지(대기). 작업지시 없이 사람이 기동한 운전
        # (실습 · 시험 생산)은 막지 않습니다 — 그 실적은 작업지시가 생길 때까지 보류됩니다.
        self.command = command
        self.line_state = line_state or (lambda: "IDLE")
        self._had_work = False
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue()
        self.pending: deque[dict[str, Any]] = deque()
        self._defect_reported = 0
        self._active_alarm_id: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._next_sync = 0.0
        self._retry_at = 0.0  # 보류 항목 재시도 시각
        self.current_work_order: str | None = None
        self.current_item: str | None = None

    @property
    def line_code(self) -> str:
        return self.codes["LINE"]

    # --- 입력 -----------------------------------------------------------------
    def on_event(self, _topic: str, ev: dict[str, Any]) -> None:
        if ev["type"] in ("CRATE_SHIPPED", "STATE"):
            self.inbox.put(ev)

    def request_maintenance(self, alert_id: int, equipment_code: str, message: str) -> None:
        self.inbox.put({"type": "PDM_ALERT", "alert_id": alert_id,
                        "equipment_code": equipment_code, "message": message})

    # --- 처리 -----------------------------------------------------------------
    def drain(self) -> None:
        if self.clock() >= self._next_sync:
            self._next_sync = self.clock() + SYNC_PERIOD_S
            try:
                self.sync_work_order()
            except Exception as exc:  # 연결 오류: 다음 주기에 다시
                self.notify("MES", self.line_code, f"작업오더 확인 실패(재시도 예정): {exc}")
        while True:
            try:
                self.pending.append(self.inbox.get_nowait())
            except queue.Empty:
                break
        # 보류된 항목(예: 작업오더 없는 실적)은 매 틱이 아니라 동기화 주기마다 다시 시도(HTTP 부하 방지)
        if self.clock() < self._retry_at:
            return
        for _ in range(len(self.pending)):
            item = self.pending.popleft()
            try:
                ok = self._handle(item)
            except Exception as exc:  # 연결 오류 등: 나중에 재시도
                self.notify("MES", self.line_code, f"MES 연동 오류(재시도 예정): {exc}")
                ok = False
            if not ok:
                # 뒤로 보내 다른 항목(예: 정비 요청)은 막지 않고, 다음 동기화 주기에 다시 시도
                self.pending.append(item)
                self._retry_at = self.clock() + SYNC_PERIOD_S
                break

    def start(self, period_s: float = 1.0) -> None:
        def loop() -> None:
            while not self._stop.wait(period_s):
                self.drain()

        self._thread = threading.Thread(target=loop, name=f"mes-link-{self.cell}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _handle(self, item: dict[str, Any]) -> bool:
        kind = item["type"]
        if kind == "STATE":
            return self._state(item)
        if kind == "CRATE_SHIPPED":
            return self._crate(item)
        if kind == "PDM_ALERT":
            return self._maintenance(item)
        return True

    # --- 작업오더 디스패치 ------------------------------------------------------
    def sync_work_order(self) -> str | None:
        """이 설비의 진행 중 작업오더를 확인하고, 없으면 다음 작업오더를 시작합니다."""
        wo = self._running()
        if wo is None and self.cfg.get("reporting.auto_start_work_order", True):
            wo = self._start_next()
        follow = self.command is not None and self.cfg.get("reporting.follow_work_orders", True)
        idle = wo is None and self._had_work and not self.pending
        if follow and idle and self.line_state() == "RUNNING":
            self._had_work = False
            self.notify("MES", self.line_code, "작업지시를 모두 마쳐 설비를 정지(대기)합니다.")
            assert self.command is not None
            self.command("stop")
        if wo is not None:
            self._had_work = True
        wo_no = str(wo["wo_no"]) if wo else None
        item = wo.get("item_code") if wo else None
        if wo_no != self.current_work_order:
            self.current_work_order = wo_no
        if item is not None and item != self.current_item:
            # 작업오더가 끝나도 설비는 마지막 품목(색) 셋업을 유지합니다(다음 품목이 오면 전환).
            self.current_item = item
            self.on_product(item)
        return wo_no

    def _running(self) -> dict[str, Any] | None:
        rows = self.peer.get("/api/mes/work-orders",
                             params={"status": "RUNNING", "cell_no": self.cell}).json()
        return sorted(rows, key=lambda w: w["id"])[0] if rows else None

    def _start_next(self) -> dict[str, Any] | None:
        mine = self.peer.get("/api/mes/work-orders",
                             params={"status": "WAITING", "cell_no": self.cell}).json()
        free = [] if mine else self.peer.get(
            "/api/mes/work-orders", params={"status": "WAITING", "unassigned": True}).json()
        for wo in sorted(mine or free, key=lambda w: (w["seq"], w["priority"], w["id"])):
            r = self.peer.post(f"/api/mes/work-orders/{wo['id']}/start", headers=ACTOR,
                               params={"cell_no": self.cell})
            if r.status_code < 300:  # 다른 설비가 먼저 가져갔으면 409 → 다음 후보
                self.notify("MES", self.line_code,
                            f"작업지시 시작: {wo['wo_no']} ({wo.get('item_code')} "
                            f"{wo['target_qty']}박스) → 설비 #{self.cell}")
                started: dict[str, Any] = r.json()
                if wo.get("item_code") and wo.get("item_code") != self.current_item:
                    self.current_item = wo.get("item_code")
                    self.on_product(self.current_item)  # 기동 전에 공급 색부터 전환
                if self.command is not None and self.cfg.get("reporting.follow_work_orders",
                                                             True) \
                        and self.line_state() in ("IDLE", "READY"):
                    self.command("start")
                return started
        return None

    # --- 이벤트 처리 --------------------------------------------------------------
    def _state(self, ev: dict[str, Any]) -> bool:
        eq_state = LINE_TO_EQUIPMENT.get(ev.get("state", "IDLE"), "IDLE")
        for role in ("LINE", "CONV", "DELTA", "UR3"):
            self.peer.post(f"/api/mes/equipment/{self.codes[role]}/state", headers=ACTOR,
                           json={"state": eq_state, "reason": ev["message"][:200]})
        if ev.get("state") == "ERROR" and self._active_alarm_id is None:
            r = self.peer.post("/api/mes/alarms", headers=ACTOR, json={
                "equipment_code": self.line_code, "code": f"E{ev.get('error_code', 0):03d}",
                "severity": "CRITICAL", "message": ev.get("error_text") or "설비 이상"})
            if r.status_code < 300:
                self._active_alarm_id = r.json()["id"]
        elif ev.get("state") != "ERROR" and self._active_alarm_id is not None:
            self.peer.post(f"/api/mes/alarms/{self._active_alarm_id}/clear", headers=ACTOR)
            self._active_alarm_id = None
        return True

    def _crate(self, ev: dict[str, Any]) -> bool:
        crate = ev["crate"]
        wo = self._running()
        if wo is None and self.cfg.get("reporting.auto_start_work_order", True):
            wo = self._start_next()  # 보류 중이던 실적: 새 작업오더가 오면 바로 시작해 보고
        wo_no = str(wo["wo_no"]) if wo else self.current_work_order
        if wo_no is None:
            if not ev.get("_warned"):
                ev["_warned"] = True
                self.notify("MES", self.line_code,
                            f"진행 중 작업오더가 없어 {crate['lot_no']} 실적 보고를 보류합니다.")
            return False
        item = (wo or {}).get("item_code") or self.current_item
        boxes = crate["boxes"]
        # 이 적재함 동안 픽 실패로 폐기된 공작물(MES 검사 · ERP 자재 폐기에 반영)
        defects = max(0, int(ev.get("defect_total", 0)) - self._defect_reported)
        r = self.peer.post("/api/mes/results", headers=ACTOR, json={
            "work_order_no": wo_no, "good_qty": len(boxes), "lot_no": crate["lot_no"],
            "child_lots": [{"lot_no": b["lot_no"], "lot_type": "BOX",
                            "qty": len(b["pieces"]) or 1} for b in boxes],
            "scrap_pieces": defects,
        })
        decision = None
        if r.status_code == 409 and "이미 존재하는 LOT" in r.text:
            pass  # 재시도 중 이미 반영됨
        elif r.status_code >= 300:
            raise RuntimeError(f"실적 등록 실패 {r.status_code}: {r.text}")
        else:
            decision = r.json().get("inspection")
            self._defect_reported += defects
        piece_item = piece_code(item.rsplit("-", 1)[-1]) if item and item.startswith("FG-BOX4-") \
            else "WP-RECT"
        for b in boxes:
            for piece in b["pieces"]:
                self.peer.post("/api/mes/lots", headers=ACTOR, json={
                    "lot_no": piece, "lot_type": "WORKPIECE", "qty": 1, "item_code": piece_item,
                    "work_order_no": wo_no, "parent_lot_no": b["lot_no"]})
        verdict = {"ACCEPT": " · 검사 합격", "REJECT": " · 검사 불합격(출고 보류)"}.get(
            decision or "", "")
        self.notify("MES", self.line_code, f"실적 보고: {crate['lot_no']} → {wo_no}{verdict}")
        if decision == "REJECT":
            return True  # 불합격 LOT 은 출고하지 않습니다(품질 판정 대기)
        if self.cfg.get("reporting.auto_ship", True):
            self._ship(wo_no, crate["lot_no"], len(boxes))
        self._next_sync = 0.0  # 작업오더가 완료됐을 수 있으니 바로 다음 작업 확인
        return True

    def _ship(self, wo_no: str, lot_no: str, qty: int) -> None:
        plan = next((p for p in self.peer.get("/api/erp/plans").json()
                     if p["work_order_no"] == wo_no or wo_no in (p.get("work_order_nos") or [])),
                    None)
        if plan is None or plan["sales_order_line_id"] is None:
            return
        line_id = plan["sales_order_line_id"]
        for order in self.peer.get("/api/erp/orders").json():
            line = next((ln for ln in order["lines"] if ln["id"] == line_id), None)
            if line is None:
                continue
            ship_qty = min(qty, line["qty"] - line["shipped_qty"])
            if ship_qty <= 0:
                return
            sh = self.peer.post("/api/erp/shipments", headers=ACTOR, json={
                "sales_order_id": order["id"],
                "lines": [{"sales_order_line_id": line_id, "qty": ship_qty, "lot_no": lot_no}]})
            if sh.status_code < 300:
                c = self.peer.post(f"/api/erp/shipments/{sh.json()['id']}/confirm",
                                   headers=ACTOR)
                if c.status_code < 300:
                    self.notify("MES", self.line_code,
                                f"ERP 출고 확정: {sh.json()['shipment_no']} ({ship_qty}박스)")
            return

    def _maintenance(self, item: dict[str, Any]) -> bool:
        r = self.peer.post("/api/mes/maintenance", headers=ACTOR, json={
            "equipment_code": item["equipment_code"], "source": "PDM_ALERT",
            "description": f"예지보전 알람 #{item['alert_id']}: {item['message']}"[:400]})
        if r.status_code >= 300:
            raise RuntimeError(f"정비 오더 생성 실패 {r.status_code}")
        mo = r.json()
        self.peer.post(f"/api/pdm/alerts/{item['alert_id']}/link", headers=ACTOR,
                       json={"maintenance_order_no": mo["mo_no"]})
        return True
