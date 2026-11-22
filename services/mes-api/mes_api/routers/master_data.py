"""MES 기준정보: 작업장 · 라우팅(공정) · 근무 달력 · 검사 계획 (`minifactory.mes-master.v1`).

파일 → 검증(미리 보기) → 적용(코드 기준 생성/갱신) → 이력. 내보내기 · 예시 파일 제공.
라우팅은 생산오더 수신 때 작업지시 공정으로 전개되고, 검사 계획은 적재함 LOT 실적마다 검사 LOT 을 만듭니다.
"""

from datetime import datetime, time
from fnmatch import fnmatch
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from factory_common.api import ActorDep, DbDep, write_audit
from factory_common.models import InspectionPlan, MasterImport, Routing, ShiftCalendar, WorkCenter
from factory_common.samples import list_samples, load_sample
from mes_api.service import SERVICE

router = APIRouter(prefix="/master", tags=["mes-master"])
FORMAT = "minifactory.mes-master.v1"
ROLES = ("FEED", "VISION", "PICK", "LOAD", "SHIP")


class ImportIn(BaseModel):
    file_name: str = Field(default="upload.json", max_length=200)
    content: dict[str, Any]
    dry_run: bool = True


# --- 조회 헬퍼(다른 라우터에서 사용) ---------------------------------------------------
def routing_for(db: Session, item_code: str) -> Routing | None:
    for r in db.scalars(select(Routing).where(Routing.active.is_(True)).order_by(Routing.id)):
        if any(fnmatch(item_code, p) for p in r.item_patterns):
            return r
    return None


def inspection_plan_for(db: Session, item_code: str) -> InspectionPlan | None:
    for p in db.scalars(select(InspectionPlan).where(InspectionPlan.active.is_(True))
                        .order_by(InspectionPlan.id)):
        if any(fnmatch(item_code, pat) for pat in p.item_patterns):
            return p
    return None


def work_center_code(db: Session, role: str, cell_no: int | None) -> str | None:
    if cell_no is None:
        return None
    wc = db.scalar(select(WorkCenter).where(WorkCenter.role == role,
                                            WorkCenter.cell_no == cell_no))
    return wc.code if wc else None


def default_calendar(db: Session) -> ShiftCalendar | None:
    return db.scalar(select(ShiftCalendar).order_by(ShiftCalendar.is_default.desc(),
                                                    ShiftCalendar.id))


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def shift_now(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """지금이 근무 시간인지(현지 시각) · 근무조 · 휴식."""
    cal = default_calendar(db)
    local = (now or datetime.now()).astimezone()
    if cal is None:
        return {"calendar": None, "working": True, "shift": None, "note": "근무 달력 없음(항상 근무)"}
    wd = local.isoweekday()
    t = local.time()
    for sh in cal.shifts:
        start, end = _hm(sh["start"]), _hm(sh["end"])
        inside = start <= t < end if start < end else (t >= start or t < end)
        if wd in cal.workdays and inside:
            on_break = any(_hm(b["start"]) <= t < _hm(b["end"]) for b in sh.get("breaks", []))
            return {"calendar": cal.code, "working": not on_break, "shift": sh["name"],
                    "on_break": on_break, "end": sh["end"]}
    return {"calendar": cal.code, "working": False, "shift": None,
            "note": "근무 시간 외(실습 시뮬레이션은 계속 운전)"}


def net_hours(cal: ShiftCalendar) -> float:
    total = 0.0
    for sh in cal.shifts:
        s, e = _hm(sh["start"]), _hm(sh["end"])
        mins = (e.hour * 60 + e.minute) - (s.hour * 60 + s.minute)
        if mins <= 0:
            mins += 24 * 60
        for b in sh.get("breaks", []):
            bs, be = _hm(b["start"]), _hm(b["end"])
            mins -= (be.hour * 60 + be.minute) - (bs.hour * 60 + bs.minute)
        total += mins / 60
    return round(total, 2)


# --- 가져오기 ----------------------------------------------------------------------
def _expand_work_centers(wc: Any) -> list[dict[str, Any]]:
    if isinstance(wc, list):
        return wc
    out = []
    template = wc.get("template", "WC-{role}-{cell:02d}")
    for cell in wc.get("cells", []):
        for r in wc.get("roles", []):
            out.append({"code": template.format(role=r["role"], cell=cell),
                        "name": f"{r['name']} #{cell}", "cell_no": cell, "role": r["role"],
                        "capacity_per_hour": r.get("capacity_per_hour", 0)})
    return out


def _validate(c: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    if c.get("format") != FORMAT:
        return [f"파일 형식이 다릅니다: format={c.get('format')!r} (필요: {FORMAT})"]
    for w in _expand_work_centers(c.get("work_centers", [])):
        if w.get("role") not in ROLES:
            errs.append(f"작업장 {w.get('code')}: role 은 {ROLES} 중 하나")
    for r in c.get("routings", []):
        if not r.get("code") or not r.get("items"):
            errs.append("라우팅: code · items 필수")
        ops = r.get("operations", [])
        if not ops:
            errs.append(f"라우팅 {r.get('code')}: 공정 없음")
        nos = [o.get("op_no") for o in ops]
        if len(set(nos)) != len(nos):
            errs.append(f"라우팅 {r.get('code')}: op_no 중복")
        for o in ops:
            if o.get("role") not in ROLES:
                errs.append(f"라우팅 {r.get('code')} 공정 {o.get('op_no')}: role 오류")
    cal = c.get("shift_calendar")
    if cal:
        for sh in cal.get("shifts", []):
            try:
                _hm(sh["start"])
                _hm(sh["end"])
            except (KeyError, ValueError):
                errs.append(f"근무조 {sh.get('code')}: start · end 는 HH:MM")
    kinds = {"BOXES_PER_CRATE", "PIECES_PER_BOX", "DEFECT_RATE"}
    for p in c.get("inspection_plans", []):
        for ch in p.get("characteristics", []):
            if ch.get("kind") not in kinds:
                errs.append(f"검사 계획 {p.get('code')} 항목 {ch.get('code')}: kind 는 {sorted(kinds)}")
    return errs


def _upsert(db: Session, model: Any, code: str, fields: dict[str, Any], summary: dict[str, Any],
            section: str, dry: bool) -> None:
    cur = db.scalar(select(model).where(model.code == code))
    sec = summary.setdefault(section, {})
    if cur is None:
        sec["created"] = sec.get("created", 0) + 1
        if not dry:
            db.add(model(code=code, **fields))
    else:
        changed = any(getattr(cur, k) != v for k, v in fields.items())
        key = "updated" if changed else "unchanged"
        sec[key] = sec.get(key, 0) + 1
        if changed and not dry:
            for k, v in fields.items():
                setattr(cur, k, v)


def run_import(db: Session, body: ImportIn, actor: str) -> dict[str, Any]:
    c = body.content
    errs = _validate(c)
    if errs:
        return {"ok": False, "dry_run": body.dry_run, "errors": errs, "summary": {}}
    dry = body.dry_run
    summary: dict[str, Any] = {}
    for w in _expand_work_centers(c.get("work_centers", [])):
        _upsert(db, WorkCenter, w["code"], {
            "name": w["name"], "cell_no": w.get("cell_no"), "role": w["role"],
            "capacity_per_hour": float(w.get("capacity_per_hour", 0)), "active": True},
            summary, "work_centers", dry)
    for r in c.get("routings", []):
        _upsert(db, Routing, r["code"], {
            "name": r.get("name", r["code"]), "item_patterns": r["items"],
            "operations": sorted(r["operations"], key=lambda o: o["op_no"]), "active": True},
            summary, "routings", dry)
    cal = c.get("shift_calendar")
    if cal:
        if not dry:
            for other in db.scalars(select(ShiftCalendar)):
                other.is_default = other.code == cal["code"]
        _upsert(db, ShiftCalendar, cal["code"], {
            "name": cal.get("name", cal["code"]), "workdays": cal.get("workdays", [1, 2, 3, 4, 5]),
            "shifts": cal["shifts"], "is_default": True}, summary, "shift_calendar", dry)
    for p in c.get("inspection_plans", []):
        _upsert(db, InspectionPlan, p["code"], {
            "name": p.get("name", p["code"]), "item_patterns": p["items"],
            "scope": p.get("scope", "CRATE"), "characteristics": p["characteristics"],
            "active": True}, summary, "inspection_plans", dry)
    out: dict[str, Any] = {"ok": True, "dry_run": dry, "errors": [], "summary": summary,
                           "title": c.get("title")}
    if dry:
        db.rollback()
        return out
    db.add(MasterImport(domain="MES", file_name=body.file_name, format=FORMAT, summary=summary,
                        imported_by=actor))
    write_audit(db, SERVICE, actor, "master.import", body.file_name, {"summary": summary})
    db.commit()
    return out


def ensure_default_master(db: Session) -> None:
    """기준정보가 비어 있으면 예시 파일로 채웁니다(시드 · 처음 실행)."""
    if db.scalar(select(Routing.id)) is None:
        run_import(db, ImportIn(file_name="mes_master.example.json",
                                content=load_sample("mes_master"), dry_run=False), "system")


# --- API ---------------------------------------------------------------------------
@router.get("")
def master(db: DbDep) -> dict[str, Any]:
    cal = default_calendar(db)
    return {
        "work_centers": [{"code": w.code, "name": w.name, "cell_no": w.cell_no, "role": w.role,
                          "capacity_per_hour": w.capacity_per_hour, "active": w.active}
                         for w in db.scalars(select(WorkCenter).order_by(WorkCenter.cell_no,
                                                                         WorkCenter.code))],
        "routings": [{"code": r.code, "name": r.name, "items": r.item_patterns,
                      "operations": r.operations, "version": r.version, "active": r.active}
                     for r in db.scalars(select(Routing).order_by(Routing.code))],
        "shift_calendar": None if cal is None else {
            "code": cal.code, "name": cal.name, "workdays": cal.workdays, "shifts": cal.shifts,
            "net_hours": net_hours(cal)},
        "inspection_plans": [{"code": p.code, "name": p.name, "items": p.item_patterns,
                              "scope": p.scope, "characteristics": p.characteristics}
                             for p in db.scalars(select(InspectionPlan).order_by(
                                 InspectionPlan.code))],
        "shift_now": shift_now(db),
    }


@router.get("/examples")
def examples() -> list[dict[str, str]]:
    return list_samples("MES")


@router.get("/examples/{key}")
def example(key: str) -> dict[str, Any]:
    try:
        data = load_sample(key)
    except (KeyError, FileNotFoundError) as exc:
        raise HTTPException(404, "없는 예시 파일입니다.") from exc
    if data.get("format") != FORMAT:
        raise HTTPException(404, "MES 예시 파일이 아닙니다.")
    return data


@router.post("/import")
def import_file(body: ImportIn, db: DbDep, actor: ActorDep) -> dict[str, Any]:
    out = run_import(db, body, actor)
    if not out["ok"] and not body.dry_run:
        raise HTTPException(422, out)
    return out


@router.get("/imports")
def imports(db: DbDep) -> list[dict[str, Any]]:
    rows = db.scalars(select(MasterImport).where(MasterImport.domain == "MES")
                      .order_by(MasterImport.id.desc()).limit(30))
    return [{"id": r.id, "file_name": r.file_name, "format": r.format, "summary": r.summary,
             "imported_by": r.imported_by, "created_at": r.created_at.isoformat()} for r in rows]


@router.get("/export")
def export(db: DbDep) -> dict[str, Any]:
    m = master(db)
    return {"format": FORMAT, "title": "MES 기준정보 내보내기",
            "work_centers": [{k: w[k] for k in ("code", "name", "cell_no", "role",
                                                 "capacity_per_hour")}
                             for w in m["work_centers"]],
            "routings": [{"code": r["code"], "name": r["name"], "items": r["items"],
                          "operations": r["operations"]} for r in m["routings"]],
            "shift_calendar": None if m["shift_calendar"] is None else {
                k: m["shift_calendar"][k] for k in ("code", "name", "workdays", "shifts")},
            "inspection_plans": [{"code": p["code"], "name": p["name"], "items": p["items"],
                                  "scope": p["scope"], "characteristics": p["characteristics"]}
                                 for p in m["inspection_plans"]]}


@router.get("/shift-now")
def current_shift(db: DbDep) -> dict[str, Any]:
    return shift_now(db)
