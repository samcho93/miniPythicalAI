"""라인 이벤트 → MES/ERP 연동 (HTTP API 경유, 서비스 경계 유지).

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

from factory_common.lineconfig import LineConfig

ACTOR = {"X-Actor": "line-gateway"}
LINE_TO_EQUIPMENT = {"RUNNING": "RUNNING", "PAUSED": "PAUSED", "ERROR": "ERROR",
                     "READY": "IDLE", "IDLE": "IDLE"}


class HttpLike(Protocol):
    def get(self, url: str, **kw: Any) -> Any: ...
    def post(self, url: str, **kw: Any) -> Any: ...


class MesLink:
    def __init__(self, cfg: LineConfig, peer: HttpLike,
                 notify: Callable[[str, str, str], None] | None = None) -> None:
        self.cfg, self.peer = cfg, peer
        self.notify = notify or (lambda *_: None)
        self.inbox: queue.Queue[dict[str, Any]] = queue.Queue()
        self.pending: deque[dict[str, Any]] = deque()
        self._defect_reported = 0
        self._active_alarm_id: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.current_work_order: str | None = None

    # --- 입력 -----------------------------------------------------------------
    def on_event(self, _topic: str, ev: dict[str, Any]) -> None:
        if ev["type"] in ("CRATE_SHIPPED", "STATE"):
            self.inbox.put(ev)

    def request_maintenance(self, alert_id: int, equipment_code: str, message: str) -> None:
        self.inbox.put({"type": "PDM_ALERT", "alert_id": alert_id,
                        "equipment_code": equipment_code, "message": message})

    # --- 처리 -----------------------------------------------------------------
    def drain(self) -> None:
        while True:
            try:
                self.pending.append(self.inbox.get_nowait())
            except queue.Empty:
                break
        for _ in range(len(self.pending)):
            item = self.pending.popleft()
            try:
                ok = self._handle(item)
            except Exception as exc:  # 연결 오류 등: 나중에 재시도
                self.notify("MES", "LINE-01", f"MES 연동 오류(재시도 예정): {exc}")
                ok = False
            if not ok:
                self.pending.append(item)
                break  # 순서 보장

    def start(self, period_s: float = 1.0) -> None:
        def loop() -> None:
            while not self._stop.wait(period_s):
                self.drain()

        self._thread = threading.Thread(target=loop, name="mes-link", daemon=True)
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

    def _state(self, ev: dict[str, Any]) -> bool:
        eq_state = LINE_TO_EQUIPMENT.get(ev.get("state", "IDLE"), "IDLE")
        for code in ("LINE-01", "CONV-01", "DELTA-01", "UR3-01"):
            self.peer.post(f"/api/mes/equipment/{code}/state", headers=ACTOR,
                           json={"state": eq_state, "reason": ev["message"][:200]})
        if ev.get("state") == "ERROR" and self._active_alarm_id is None:
            r = self.peer.post("/api/mes/alarms", headers=ACTOR, json={
                "equipment_code": "LINE-01", "code": f"E{ev.get('error_code', 0):03d}",
                "severity": "CRITICAL", "message": ev.get("error_text") or "라인 이상"})
            if r.status_code < 300:
                self._active_alarm_id = r.json()["id"]
        elif ev.get("state") != "ERROR" and self._active_alarm_id is not None:
            self.peer.post(f"/api/mes/alarms/{self._active_alarm_id}/clear", headers=ACTOR)
            self._active_alarm_id = None
        return True

    def _running_work_order(self) -> str | None:
        running = self.peer.get("/api/mes/work-orders", params={"status": "RUNNING"}).json()
        if running:
            return str(sorted(running, key=lambda w: w["id"])[0]["wo_no"])
        if not self.cfg.get("reporting.auto_start_work_order", True):
            return None
        waiting = self.peer.get("/api/mes/work-orders", params={"status": "WAITING"}).json()
        if not waiting:
            return None
        wo = sorted(waiting, key=lambda w: w["id"])[0]
        self.peer.post(f"/api/mes/work-orders/{wo['id']}/start", headers=ACTOR)
        self.notify("MES", "LINE-01", f"작업오더 자동 시작: {wo['wo_no']}")
        return str(wo["wo_no"])

    def _crate(self, ev: dict[str, Any]) -> bool:
        crate = ev["crate"]
        wo_no = self._running_work_order()
        self.current_work_order = wo_no
        if wo_no is None:
            if not ev.get("_warned"):
                ev["_warned"] = True
                self.notify("MES", "LINE-01",
                            f"진행 중 작업오더가 없어 {crate['lot_no']} 실적 보고를 보류합니다.")
            return False
        boxes = crate["boxes"]
        r = self.peer.post("/api/mes/results", headers=ACTOR, json={
            "work_order_no": wo_no, "good_qty": len(boxes), "lot_no": crate["lot_no"],
            "child_lots": [{"lot_no": b["lot_no"], "lot_type": "BOX",
                            "qty": len(b["pieces"]) or 1} for b in boxes],
        })
        if r.status_code == 409 and "이미 존재하는 LOT" in r.text:
            pass  # 재시도 중 이미 반영됨
        elif r.status_code >= 300:
            raise RuntimeError(f"실적 등록 실패 {r.status_code}: {r.text}")
        for b in boxes:
            for piece in b["pieces"]:
                self.peer.post("/api/mes/lots", headers=ACTOR, json={
                    "lot_no": piece, "lot_type": "WORKPIECE", "qty": 1, "item_code": "WP-RECT",
                    "work_order_no": wo_no, "parent_lot_no": b["lot_no"]})
        defects = int(ev.get("defect_total", 0)) - self._defect_reported
        if defects > 0:
            self.peer.post("/api/mes/quality", headers=ACTOR, json={
                "defect_code": "MISSED_PICK", "qty": defects, "work_order_no": wo_no,
                "detail": {"source": "REJECT_SENSOR", "unit": "pieces"}})
            self._defect_reported += defects
        self.notify("MES", "LINE-01", f"실적 보고: {crate['lot_no']} → {wo_no}")
        if self.cfg.get("reporting.auto_ship", True):
            self._ship(wo_no, crate["lot_no"], len(boxes))
        return True

    def _ship(self, wo_no: str, lot_no: str, qty: int) -> None:
        plan = next((p for p in self.peer.get("/api/erp/plans").json()
                     if p["work_order_no"] == wo_no), None)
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
                    self.notify("MES", "LINE-01",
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
