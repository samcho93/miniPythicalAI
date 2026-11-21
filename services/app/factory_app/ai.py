"""AI 에이전트: API 키 등록 · ERP/MES 도우미 · AI 로 생산계획 구성하기.

- 키: 사용자가 올린 키 파일(이 PC 하나)을 암호화해 보관(factory_ai.keystore). 등록되면 플랫폼 전체(정비 권고 ·
  예지보전 분석 · 도우미 · AI 생산계획)가 Claude 를 씁니다. 없으면 규칙 기반으로 동작합니다(외부 호출 없음).
- 도우미는 ERP · MES API 를 **도구로 조회**해 답합니다. 쓰기 도구는 AI 생산계획의
  "초안 작성 · 배정 재계산"뿐이며, 확정(생산 계획 완료) · 생산 시작은 사람이 화면 버튼으로 합니다
  (불변 원칙 4: AI 는 권고만).
- 서비스 경계: 도구는 자기 자신(peer)으로 HTTP 를 보내 ERP · MES · 라인 API 를 부릅니다.
"""

import json
import re
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from factory_ai import keystore, llm_client
from factory_common.api import ActorDep, DbDep, write_audit
from factory_common.cells import COLORS, MAX_CELLS, color_of_item, product_code
from factory_common.models import AiConversation

router = APIRouter(prefix="/api/ai", tags=["ai"])
SERVICE = "ai"
Channel = Literal["ERP", "MES", "PLAN"]
MAX_TURNS = 8
HISTORY = 20

COLOR_WORDS: dict[str, tuple[str, ...]] = {
    "WHT": ("화이트", "흰색", "하얀", "백색", "white", "wht"),
    "RED": ("레드", "빨강", "빨간", "적색", "red"),
    "YEL": ("옐로", "옐로우", "노랑", "노란", "황색", "yellow", "yel"),
    "GRN": ("그린", "초록", "녹색", "green", "grn"),
    "BLU": ("블루", "파랑", "파란", "청색", "blue", "blu"),
}


# --- 도구 ---------------------------------------------------------------------------
class Tools:
    """에이전트 도구: peer(HTTP) 로 ERP · MES · 라인 API 를 부르고 결과를 짧게 줄입니다."""

    def __init__(self, peer: Any, actor: str) -> None:
        self.peer = peer
        self.actor = actor
        self._items: dict[int, str] | None = None
        self.schedule: dict[str, Any] | None = None  # 이번 턴에 만든 · 바꾼 계획서
        self.used: list[str] = []

    def _get(self, path: str, **params: Any) -> Any:
        r = self.peer.get(path, params={k: v for k, v in params.items() if v is not None},
                          headers={"X-Actor": "ai-agent"})
        if r.status_code >= 400:
            raise ValueError(f"{path} → {r.status_code}: {r.text[:200]}")
        return r.json()

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        from urllib.parse import quote
        r = self.peer.post(path, json=body, headers={"X-Actor": quote(f"{self.actor} (AI)")})
        if r.status_code >= 400:
            detail = r.json().get("detail") if r.headers.get("content-type", "").startswith(
                "application/json") else r.text
            raise ValueError(f"요청 거부({r.status_code}): {detail}")
        return r.json()

    def _item_codes(self) -> dict[int, str]:
        if self._items is None:
            self._items = {i["id"]: i["code"] for i in self._get("/api/erp/items")}
        return self._items

    # 조회 도구 ---------------------------------------------------------------------
    def list_products(self) -> Any:
        return [{"color": c.key, "name": c.name_ko, "item_code": product_code(c.key),
                 "unit": "박스(공작물 4개입)"} for c in COLORS.values()]

    def erp_summary(self) -> Any:
        return self._get("/api/erp/summary")

    def list_sales_orders(self, open_only: bool = True) -> Any:
        codes = self._item_codes()
        out = []
        for o in self._get("/api/erp/orders"):
            if open_only and o["status"] == "SHIPPED":
                continue
            out.append({"order_no": o["order_no"], "status": o["status"],
                        "due_date": o["due_date"], "priority": o.get("priority"),
                        "lines": [{"item_code": codes.get(ln["item_id"]), "qty": ln["qty"],
                                   "shipped_qty": ln["shipped_qty"],
                                   "remaining": ln["qty"] - ln["shipped_qty"]}
                                  for ln in o["lines"]]})
        return out[:40]

    def get_inventory(self) -> Any:
        return self._get("/api/erp/inventory")

    def get_mrp(self) -> Any:
        return self._get("/api/erp/mrp")

    def list_schedules(self) -> Any:
        return [{k: s.get(k) for k in ("id", "schedule_no", "name", "plan_date", "status",
                                       "shift_hours", "source", "lines", "allocation")}
                for s in self._get("/api/erp/schedules", limit=8)]

    def list_work_orders(self, status: str | None = None) -> Any:
        rows = self._get("/api/mes/work-orders")
        keep = ("wo_no", "item_code", "status", "target_qty", "good_qty", "defect_qty",
                "cell_no", "seq", "planned_start", "planned_end", "started_at", "completed_at")
        return [{k: w.get(k) for k in keep} for w in rows
                if status is None or w.get("status") == status][:40]

    def get_dispatch_board(self) -> Any:
        return self._get("/api/mes/dispatch")

    def get_factory_status(self) -> Any:
        f = self._get("/api/line/factory")
        cells = []
        for c in f.get("cells", []):
            line = c.get("line") or {}
            cells.append({"cell_no": c.get("cell_no"), "state": line.get("state"),
                          "error": line.get("error_text"), "product": c.get("product"),
                          "work_order_no": c.get("work_order_no"),
                          "counters": line.get("counters"),
                          "pdm_levels": (c.get("pdm") or {}).get("equipment_levels")})
        return {"cell_count": f.get("cell_count"), "max_cells": MAX_CELLS, "cells": cells}

    def get_oee(self) -> Any:
        return self._get("/api/mes/oee")

    def list_alarms_and_maintenance(self) -> Any:
        return {"alarms": self._get("/api/mes/alarms")[:15],
                "maintenance": self._get("/api/mes/maintenance")[:15],
                "pdm_alerts": self._get("/api/pdm/alerts")[:10]}

    # 쓰기 도구(AI 생산계획 전용: 초안까지만) -----------------------------------------
    def create_schedule_draft(self, name: str, lines: list[dict[str, Any]],
                              shift_hours: float = 8.0, cell_count: int | None = None,
                              changeover_min: float = 5.0, note: str | None = None) -> Any:
        today = date.today()
        body_lines = []
        for ln in lines:
            color = str(ln.get("color", "")).upper()
            if color not in COLORS:
                raise ValueError(f"알 수 없는 색: {color} (WHT/RED/YEL/GRN/BLU)")
            due = ln.get("due_in_days")
            body_lines.append({"item_code": product_code(color), "qty": int(ln["qty"]),
                               "priority": int(ln.get("priority") or 3),
                               "due_date": (today + timedelta(days=int(due))).isoformat()
                               if due is not None else None})
        sc = self._post("/api/erp/schedules", {
            "name": name[:120], "plan_date": today.isoformat(), "shift_hours": shift_hours,
            "cell_count": cell_count, "changeover_min": changeover_min, "source": "AI",
            "note": (note or "AI 로 생산계획 구성하기 초안")[:2000], "lines": body_lines})
        self.schedule = sc
        return _schedule_brief(sc)

    def reallocate_schedule(self, schedule_id: int, cell_count: int | None = None,
                            shift_hours: float | None = None,
                            changeover_min: float | None = None) -> Any:
        sc = self._post(f"/api/erp/schedules/{schedule_id}/allocate", {
            "cell_count": cell_count, "shift_hours": shift_hours,
            "changeover_min": changeover_min})
        self.schedule = sc
        return _schedule_brief(sc)

    def run(self, name: str, args: dict[str, Any]) -> Any:
        fn: Callable[..., Any] | None = getattr(self, name, None)
        if name.startswith("_") or name in ("run",) or fn is None:
            raise ValueError(f"없는 도구: {name}")
        self.used.append(name)
        return fn(**args)


def _schedule_brief(sc: dict[str, Any]) -> dict[str, Any]:
    alloc = sc.get("allocation") or {}
    return {"id": sc["id"], "schedule_no": sc["schedule_no"], "status": sc["status"],
            "lines": [{"item_code": ln["item_code"], "qty": ln["qty"], "due": ln["due_date"]}
                      for ln in sc.get("lines", [])],
            "allocation": {
                "cells_used": alloc.get("cells_used"), "fixed_cell_count": alloc.get("cell_count"),
                "makespan_h": round(float(alloc.get("makespan_min") or 0) / 60, 2),
                "shift_h": round(float(alloc.get("shift_min") or 0) / 60, 2),
                "boxes_per_hour_per_cell": alloc.get("boxes_per_hour"),
                "feasible": alloc.get("feasible"), "warnings": alloc.get("warnings"),
                "cells": [{"cell_no": c["cell"], "load_h": round(c["load_min"] / 60, 2),
                           "utilization": c.get("utilization"),
                           "jobs": [{"seq": j["seq"], "color": j["color"], "qty": j["qty"],
                                     "minutes": round(j["minutes"], 1)} for j in c["jobs"]]}
                          for c in alloc.get("cells", [])]}}


_OBJ: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}
TOOL_SPECS: dict[str, dict[str, Any]] = {
    "list_products": {"description": "생산 가능한 제품(색상 5종, 박스 단위) 목록.",
                      "input_schema": _OBJ},
    "erp_summary": {"description": "ERP 요약: 미출고 수주 · 색상별 잔량 · 납기 임박/지연 · 재고 금액 · "
                                   "자재 부족 · 오늘 계획 · 출고.", "input_schema": _OBJ},
    "list_sales_orders": {
        "description": "수주 목록(품목 · 수량 · 출고 · 잔량 · 납기 · 우선순위).",
        "input_schema": {"type": "object", "properties": {"open_only": {
            "type": "boolean", "description": "미출고만(기본 true)"}},
            "additionalProperties": False}},
    "get_inventory": {"description": "품목별 재고(현재고 · 안전재고).", "input_schema": _OBJ},
    "get_mrp": {"description": "MRP: BOM 전개 소요 − (재고 + 발주잔) + 안전재고 → 부족 · 권장 발주.",
                "input_schema": _OBJ},
    "list_schedules": {"description": "최근 생산계획서(상태 · 라인 · 설비 배정).",
                       "input_schema": _OBJ},
    "list_work_orders": {
        "description": "MES 작업지시(상태 · 설비 · 순서 · 계획/실제 시각 · 실적).",
        "input_schema": {"type": "object", "properties": {"status": {
            "type": "string", "enum": ["WAITING", "IN_PROGRESS", "COMPLETED", "STOPPED"]}},
            "additionalProperties": False}},
    "get_dispatch_board": {"description": "MES 디스패치 보드(설비별 대기열 · 진행 중 작업).",
                           "input_schema": _OBJ},
    "get_factory_status": {"description": "설비(셀)별 운전 상태 · 생산 색상 · 작업지시 · 카운터 · "
                                          "예지보전 단계.", "input_schema": _OBJ},
    "get_oee": {"description": "OEE(가동률 · 성능 · 품질).", "input_schema": _OBJ},
    "list_alarms_and_maintenance": {"description": "설비 알람 · 정비 오더 · 예지보전 알람.",
                                    "input_schema": _OBJ},
    "create_schedule_draft": {
        "description": "생산계획서 초안(DRAFT)을 만들고 설비 배정(설비 몇 대 · 설비별 생산량 · 순서)을 "
                       "자동 계산합니다. 확정 · 생산 시작은 사람이 화면에서 합니다.",
        "input_schema": {"type": "object", "properties": {
            "name": {"type": "string", "description": "계획서 이름(예: 11/22 생산계획)"},
            "lines": {"type": "array", "minItems": 1, "items": {
                "type": "object", "properties": {
                    "color": {"type": "string", "enum": list(COLORS)},
                    "qty": {"type": "integer", "minimum": 1, "description": "박스 수"},
                    "priority": {"type": "integer", "minimum": 1, "maximum": 5,
                                 "description": "1=가장 높음"},
                    "due_in_days": {"type": "integer", "minimum": 0}},
                "required": ["color", "qty"], "additionalProperties": False}},
            "shift_hours": {"type": "number", "description": "가용 시간(시간, 기본 8)"},
            "cell_count": {"type": "integer", "minimum": 1, "maximum": MAX_CELLS,
                           "description": "설비 수 고정(생략하면 자동)"},
            "changeover_min": {"type": "number", "description": "품목 전환 시간(분)"},
            "note": {"type": "string"}},
            "required": ["name", "lines"], "additionalProperties": False}},
    "reallocate_schedule": {
        "description": "DRAFT · CONFIRMED 계획서의 설비 배정을 다시 계산"
                       "(설비 수 · 가용 시간 · 전환 시간 변경).",
        "input_schema": {"type": "object", "properties": {
            "schedule_id": {"type": "integer"},
            "cell_count": {"type": "integer", "minimum": 1, "maximum": MAX_CELLS},
            "shift_hours": {"type": "number"}, "changeover_min": {"type": "number"}},
            "required": ["schedule_id"], "additionalProperties": False}},
}
READ_COMMON = ["list_products", "get_factory_status", "list_schedules"]
CHANNEL_TOOLS: dict[str, list[str]] = {
    "ERP": [*READ_COMMON, "erp_summary", "list_sales_orders", "get_inventory", "get_mrp",
            "list_work_orders"],
    "MES": [*READ_COMMON, "list_work_orders", "get_dispatch_board", "get_oee",
            "list_alarms_and_maintenance"],
    "PLAN": [*READ_COMMON, "erp_summary", "list_sales_orders", "get_inventory", "get_mrp",
             "list_work_orders", "create_schedule_draft", "reallocate_schedule"],
}

BASE_PROMPT = """당신은 교육용 스마트 미니팩토리(직사각형 공작물 5색 · 박스 4개입 · 설비 1~4대)의
업무 도우미입니다. 항상 한국어로, 짧고 구체적으로 답합니다.
숫자는 도구로 조회한 값만 쓰고 추측하지 않습니다.
설비 1대 = 작업대 하나(컨베이어 · 델타 · UR3 · 카메라 · PLC)이며, 한 번에 한 색만 생산합니다.
완제품 단위는 박스입니다.
안전: 정지 · 감속 · 비상정지 판단은 PLC 와 사람이 합니다. 당신은 조회 · 설명 · 권고만 하며,
로봇을 움직이거나 작업지시를 시작 · 확정하지 않습니다.
필요하면 사용자가 어느 화면에서 무엇을 누르면 되는지 안내하세요."""
CHANNEL_PROMPT: dict[str, str] = {
    "ERP": "지금 사용자는 ERP 화면(영업 · 생산계획 · 자재(MRP) · 구매 · 재고 · 출고 · "
           "기준정보)에 있습니다.",
    "MES": "지금 사용자는 MES 화면(디스패치 · 작업지시 · 실적 · LOT 추적 · 품질 · 설비 · "
           "정비)에 있습니다.",
    "PLAN": """지금은 'AI 로 생산계획 구성하기'입니다. 사용자의 말
(예: "오늘 레드 20, 블루 10 만들자", "미출고 수주 전부 오늘 처리")을 생산계획서 초안으로 만듭니다.
1) 필요하면 erp_summary · list_sales_orders · get_inventory 로 잔량 · 재고를 확인합니다.
   (완제품 재고는 수량에서 뺄 수 있음)
2) create_schedule_draft 로 초안을 만듭니다. 설비 수 · 설비별 생산량은 서버가 자동 배정하며,
   사용자가 설비 수를 말하면 cell_count 로 고정합니다.
3) 배정 결과(필요 설비 수 · 설비별 색 · 수량 · 예상 소요 · 가용 시간 안 완료 여부 · 경고)를
   표처럼 요약하고, 검토 후 화면의 [계획 확정] → [생산 시작] 버튼을 누르라고 안내합니다.
   직접 확정 · 시작하지 않습니다.
수정 요청이 오면 reallocate_schedule 로 다시 배정하거나 새 초안을 만듭니다.
오늘 날짜: {today}.""",
}


def _system(channel: str) -> str:
    return BASE_PROMPT + "\n" + CHANNEL_PROMPT[channel].replace("{today}", date.today().isoformat())


# --- 규칙 기반(키 없음) -------------------------------------------------------------
def parse_plan_request(text: str) -> dict[str, Any]:
    """'레드 20, 블루 10박스 · 설비 3대 · 6시간' → {lines, cell_count, shift_hours, from_orders}."""
    low = text.lower()
    lines: dict[str, int] = {}
    for color, words in COLOR_WORDS.items():
        for w in words:
            for m in re.finditer(re.escape(w) + r"\s*(?:색|제품)?\s*[:=\-]?\s*(\d{1,5})", low):
                lines[color] = lines.get(color, 0) + int(m.group(1))
            if color in lines:
                break
    cells = re.search(r"설비\s*(\d)\s*대|(\d)\s*대", text)
    hours = re.search(r"(\d+(?:\.\d+)?)\s*시간", text)
    cell_count = int(cells.group(1) or cells.group(2)) if cells else None
    return {"lines": lines,
            "cell_count": cell_count if cell_count and 1 <= cell_count <= MAX_CELLS else None,
            "shift_hours": float(hours.group(1)) if hours else None,
            "from_orders": not lines or any(k in text for k in ("수주", "주문", "잔량", "미출고"))}


def _dur(h: float) -> str:
    return f"{h * 60:.0f}분" if h < 1 else f"{h:.1f}시간"


def _fmt_alloc(sc: dict[str, Any]) -> str:
    a = _schedule_brief(sc)["allocation"]
    rows = []
    for c in a["cells"]:
        jobs = ", ".join(f"{COLORS[j['color']].name_ko} {j['qty']}박스" for j in c["jobs"])
        rows.append(f"- 설비 #{c['cell_no']}: {jobs or '배정 없음'} (약 {_dur(c['load_h'])})")
    head = (f"설비 {a['cells_used']}대 가동 · 예상 소요 {_dur(a['makespan_h'])} / 가용 "
            f"{_dur(a['shift_h'])}"
            + (" · 가용 시간 안 완료" if a["feasible"] else " · ⚠ 가용 시간 초과"))
    warns = [f"⚠ {w}" for w in a.get("warnings") or []]
    return "\n".join([head, *rows, *warns])


def rules_reply(channel: str, text: str, tools: Tools) -> str:
    note = "(규칙 기반 도우미 — API 키를 등록하면 Claude 가 대화로 답합니다.)\n"
    t = text.lower()
    if channel == "PLAN":
        req = parse_plan_request(text)
        lines = dict(req["lines"])
        if req["from_orders"] and not lines:
            lines = {c: q for c, q in tools.run("erp_summary", {}).get("backlog_by_color", {}).items()
                     if q > 0}
        if not lines:
            return note + ("만들 제품을 찾지 못했습니다. 예) \"레드 20, 블루 10박스\", \"미출고 수주 전부\", "
                           "\"화이트 30 설비 2대 6시간\"")
        brief = tools.run("create_schedule_draft", {
            "name": f"{date.today():%m/%d} AI 생산계획",
            "lines": [{"color": c, "qty": q} for c, q in lines.items()],
            "shift_hours": req["shift_hours"] or 8.0, "cell_count": req["cell_count"],
            "note": f"요청: {text[:300]}"})
        sc = tools.schedule or {}
        what = ", ".join(f"{COLORS[c].name_ko} {q}박스" for c, q in lines.items())
        return (note + f"생산계획서 초안 {brief['schedule_no']}를 만들었습니다: {what}\n"
                + _fmt_alloc(sc) + "\n검토 후 [계획 확정] → [생산 시작]을 눌러 주세요.")
    out: list[str] = [note]
    if any(k in t for k in ("재고", "inventory")):
        inv = tools.run("get_inventory", {})
        out.append(f"재고 품목 {len(inv)}개: " + ", ".join(
            f"{i['item_code']} {i['qty_on_hand']}" for i in inv[:12]))
    if any(k in t for k in ("mrp", "자재", "부족", "발주", "구매")):
        rows = [r for r in tools.run("get_mrp", {})["rows"] if r.get("shortage", 0) > 0]
        out.append("자재 부족 없음" if not rows else "자재 부족: " + ", ".join(
            f"{r['item_code']} {r['shortage']} (권장 발주 {r.get('suggested_qty')})"
            for r in rows[:8]))
    if any(k in t for k in ("수주", "주문", "납기", "잔량")):
        orders = tools.run("list_sales_orders", {})
        out.append(f"미출고 수주 {len(orders)}건: " + "; ".join(
            f"{o['order_no']}(납기 {o['due_date'] or '-'}) "
            + ", ".join(f"{ln['item_code']} 잔량 {ln['remaining']}" for ln in o["lines"])
            for o in orders[:6]))
    if any(k in t for k in ("작업지시", "작업 지시", "작업오더", "실적", "진행")):
        wos = tools.run("list_work_orders", {})
        act = [w for w in wos if w["status"] in ("IN_PROGRESS", "WAITING")]
        out.append(f"진행 · 대기 작업지시 {len(act)}건: " + "; ".join(
            f"{w['wo_no']} {w['item_code']} {w['good_qty']}/{w['target_qty']} "
            f"(설비 #{w['cell_no'] or '-'} · {w['status']})" for w in act[:8]))
    if any(k in t for k in ("알람", "정비", "고장", "보전")):
        a = tools.run("list_alarms_and_maintenance", {})
        out.append(f"설비 알람 {len(a['alarms'])}건 · 정비 오더 {len(a['maintenance'])}건 · "
                   f"예지보전 알람 {len(a['pdm_alerts'])}건")
    if "oee" in t or "가동률" in t:
        o = tools.run("get_oee", {})
        out.append(f"OEE {o.get('oee', 0):.1%} (가동 {o.get('availability', 0):.1%} · "
                   f"성능 {o.get('performance', 0):.1%} · 품질 {o.get('quality', 0):.1%})")
    if any(k in t for k in ("설비", "라인", "상태", "가동")) or len(out) == 1:
        f = tools.run("get_factory_status", {})
        out.append(f"설비 {f['cell_count']}대: " + "; ".join(
            f"#{c['cell_no']} {c['state']} · {((c.get('product') or {}).get('color_name')) or '-'}"
            f" · 작업지시 {c.get('work_order_no') or '없음'}" for c in f["cells"]))
        if channel == "ERP" and len(out) == 2:
            s = tools.run("erp_summary", {})
            out.append(f"미출고 수주 {s['open_orders']}건 · 잔량 {s['backlog_boxes']}박스 · "
                       f"납기 임박 {s['due_soon']} · 지연 {s['late']} · 자재 부족 {s['shortage_items']}품목")
    return "\n".join(out)


# --- Claude 루프 --------------------------------------------------------------------
def _error_text(exc: Exception) -> str:
    import anthropic

    if isinstance(exc, anthropic.AuthenticationError):
        return "API 키 인증 실패 — 등록한 키를 확인하세요."
    if isinstance(exc, anthropic.RateLimitError):
        return "요청 한도 초과 — 잠시 후 다시 시도하세요."
    if isinstance(exc, anthropic.APIStatusError):
        return f"API 오류 {exc.status_code}"
    if isinstance(exc, anthropic.APIConnectionError):
        return "네트워크 연결 실패"
    return f"{type(exc).__name__}: {exc}"[:300]


def claude_reply(client: Any, channel: str, history: list[dict[str, Any]], text: str,
                 tools: Tools) -> tuple[str, dict[str, int]]:
    names = CHANNEL_TOOLS[channel]
    specs = [{"name": n, **TOOL_SPECS[n]} for n in names]
    msgs: list[dict[str, Any]] = [{"role": m["role"], "content": m["content"]}
                                  for m in history[-HISTORY:] if m.get("content")]
    msgs.append({"role": "user", "content": text})
    usage = {"input_tokens": 0, "output_tokens": 0}
    reply = ""
    for _ in range(MAX_TURNS):
        resp = client.messages.create(
            model=llm_client.model_name(), max_tokens=8000, system=_system(channel),
            tools=specs, messages=msgs, thinking={"type": "adaptive"})
        usage["input_tokens"] += resp.usage.input_tokens
        usage["output_tokens"] += resp.usage.output_tokens
        msgs.append({"role": "assistant", "content": resp.content})
        reply = "\n".join(b.text for b in resp.content if b.type == "text").strip() or reply
        if resp.stop_reason == "refusal":
            return "요청에 답할 수 없습니다.", usage
        if resp.stop_reason != "tool_use":
            break
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            try:
                if b.name not in names:
                    raise ValueError(f"이 화면에서 쓸 수 없는 도구: {b.name}")
                out = tools.run(b.name, dict(b.input or {}))
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": json.dumps(out, ensure_ascii=False, default=str)[:30000]})
            except (ValueError, TypeError, KeyError) as e:
                results.append({"type": "tool_result", "tool_use_id": b.id,
                                "content": str(e)[:1000], "is_error": True})
        msgs.append({"role": "user", "content": results})
    else:
        reply = reply or "도구 호출이 너무 많아 멈췄습니다. 질문을 나눠 주세요."
    return reply or "(빈 응답)", usage


# --- API -----------------------------------------------------------------------------
class KeyIn(BaseModel):
    content: str = Field(min_length=10, max_length=20_000, description="키 파일 내용(텍스트)")
    label: str = Field(default="", max_length=80, description="파일 이름 등 메모")


class ChatIn(BaseModel):
    channel: Channel
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: int | None = None


@router.get("/status")
def ai_status() -> dict[str, Any]:
    return {**llm_client.status(),
            "note": "AI 는 조회 · 설명 · 권고만 합니다. 확정 · 생산 시작 · 정지는 사람이 합니다."}


@router.post("/key", status_code=201)
def upload_key(body: KeyIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    try:
        provider, key = keystore.parse_key_file(body.content)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    stored = keystore.save_key(provider, key, body.label)
    write_audit(db, SERVICE, actor, "ai.key.register", provider,
                {"label": stored.label, "key": keystore.mask(key)})
    db.commit()
    return llm_client.status()


@router.delete("/key")
def remove_key(db: DbDep, actor: ActorDep) -> dict[str, Any]:
    removed = keystore.delete_key()
    write_audit(db, SERVICE, actor, "ai.key.delete", "anthropic", {"removed": removed})
    db.commit()
    return {**llm_client.status(), "removed": removed}


def _conv_out(c: AiConversation, full: bool = True) -> dict[str, Any]:
    out = {"id": c.id, "channel": c.channel, "title": c.title, "created_by": c.created_by,
           "created_at": c.created_at.isoformat(), "updated_at": c.updated_at.isoformat(),
           "count": len(c.messages or [])}
    if full:
        out["messages"] = c.messages or []
    return out


@router.get("/conversations")
def list_conversations(db: DbDep, channel: Channel | None = None) -> list[dict[str, Any]]:
    stmt = select(AiConversation).order_by(AiConversation.updated_at.desc()).limit(30)
    if channel:
        stmt = stmt.where(AiConversation.channel == channel)
    return [_conv_out(c, full=False) for c in db.scalars(stmt)]


@router.get("/conversations/{cid}")
def get_conversation(cid: int, db: DbDep) -> dict[str, Any]:
    c = db.get(AiConversation, cid)
    if c is None:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    return _conv_out(c)


@router.delete("/conversations/{cid}", status_code=204)
def delete_conversation(cid: int, db: DbDep, actor: ActorDep) -> None:
    c = db.get(AiConversation, cid)
    if c is None:
        raise HTTPException(404, "대화를 찾을 수 없습니다.")
    db.delete(c)
    write_audit(db, SERVICE, actor, "ai.conversation.delete", str(cid), {})
    db.commit()


@router.post("/chat")
def chat(body: ChatIn, request: Request, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    """도우미 대화 한 턴. 키가 있으면 Claude(도구 사용), 없으면 규칙 기반. 대화는 DB 에 남깁니다."""
    conv = db.get(AiConversation, body.conversation_id) if body.conversation_id else None
    if conv is not None and conv.channel != body.channel:
        conv = None
    # 도구가 자기 자신(HTTP)으로 쓰기를 하므로, 이 세션의 쓰기(대화 저장)는 답을 만든 뒤에 합니다.
    history = list(conv.messages or []) if conv is not None else []
    db.rollback()
    tools = Tools(request.app.state.peer, actor or "anonymous")
    provider, _key, _src = llm_client.resolve()
    client = llm_client.client() if provider == "anthropic" else None
    started = time.perf_counter()
    status, error, usage = "OK", None, {"input_tokens": 0, "output_tokens": 0}
    try:
        if client is not None:
            reply, usage = claude_reply(client, body.channel, history, body.message, tools)
        else:
            provider = "rules"
            reply = rules_reply(body.channel, body.message, tools)
    except ValueError as e:  # 규칙 기반 도구 오류(예: 배정 거부)
        status, error, reply = "ERROR", str(e)[:400], f"처리하지 못했습니다: {e}"
    except Exception as e:  # noqa: BLE001 — API 오류는 규칙 기반으로 대신 답함
        status, error = "FALLBACK", _error_text(e)
        provider = "rules"
        try:
            reply = f"⚠ Claude 호출 실패({error}) — 규칙 기반으로 답합니다.\n" + rules_reply(
                body.channel, body.message, tools)
        except ValueError as e2:
            reply = f"⚠ Claude 호출 실패({error}). 처리하지 못했습니다: {e2}"
    ms = int((time.perf_counter() - started) * 1000)
    now = datetime.now(UTC)
    ts = now.isoformat()
    if body.conversation_id is not None and conv is not None:
        conv = db.get(AiConversation, body.conversation_id)
    if conv is None:
        conv = AiConversation(channel=body.channel, title=body.message[:60], messages=[],
                              created_by=actor or "anonymous", created_at=now, updated_at=now)
        db.add(conv)
        db.flush()
    turn = {"role": "assistant", "content": reply, "ts": ts, "provider": provider,
            "tools": tools.used, "status": status, "latency_ms": ms, **usage}
    if tools.schedule is not None:
        turn["schedule_id"] = tools.schedule["id"]
    conv.messages = [*history, {"role": "user", "content": body.message, "ts": ts,
                                "by": actor or "anonymous"}, turn]
    conv.updated_at = datetime.now(UTC)
    write_audit(db, SERVICE, actor or "anonymous", f"ai.chat.{body.channel.lower()}",
                str(conv.id), {"message": body.message[:300], "tools": tools.used,
                               "provider": provider, "schedule_id": turn.get("schedule_id")})
    db.commit()
    return {"conversation_id": conv.id, "reply": reply, "provider": provider, "status": status,
            "error": error, "tools": tools.used, "schedule": tools.schedule,
            "latency_ms": ms, **usage}


__all__ = ["router", "parse_plan_request", "color_of_item"]
