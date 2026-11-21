"""생산계획 → 설비 배정(몇 대를 돌리고, 설비마다 무엇을 얼마나 · 어떤 순서로 만들지).

규칙(교육용 · 설명 가능한 휴리스틱):
1) 설비 1대는 한 번에 한 색만 생산합니다. 다른 색으로 바꾸면 품목 전환 시간(changeover)이 듭니다.
2) 필요한 설비 수 = max(색 가짓수, 총 소요시간 ÷ 가용시간) 를 1~max_cells 로 자른 값(지정하면 그 값).
   색이 설비보다 많으면 한 설비가 여러 색을 순서대로(전환 시간 포함) 생산합니다.
3) 한 색의 소요시간이 가용시간보다 길고 남는 설비가 있으면 그 색을 여러 설비로 나눕니다.
4) 배정은 LPT(긴 작업 먼저 → 가장 덜 바쁜 설비, 같은 색을 하던 설비 우선)로 부하를 고르게 합니다.
5) 같은 설비 안의 순서: 우선순위(1 긴급) → 납기 → 큰 작업.
결과의 시각은 계획 시작 시각 기준 분(min). 사이클은 line.yaml ideal_cycle_s × BOX_CAPACITY ÷ 효율.
"""

import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from factory_common.cells import COLORS, MAX_CELLS, color_of_item


@dataclass
class Demand:
    """계획 품목 1줄(수주 라인 또는 수동 입력)."""

    item_code: str
    qty: int  # 박스
    priority: int = 3
    due_date: date | None = None
    ref: str | None = None  # 계획 번호 등(작업지시 연결용)


@dataclass
class Job:
    item_code: str
    color: str
    qty: int
    minutes: float
    priority: int
    due_date: date | None
    ref: str | None
    part: int = 1  # 나눈 경우 몇 번째 조각
    parts: int = 1
    seq: int = 0
    start_min: float = 0.0
    end_min: float = 0.0
    changeover_min: float = 0.0


@dataclass
class CellPlan:
    cell: int
    jobs: list[Job] = field(default_factory=list)
    load_min: float = 0.0

    @property
    def last_color(self) -> str | None:
        return self.jobs[-1].color if self.jobs else None


@dataclass
class Allocation:
    cells_used: int
    max_cells: int
    shift_min: float
    box_cycle_s: float
    boxes_per_hour: float
    total_min: float
    makespan_min: float
    feasible: bool
    cells: list[CellPlan]
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        for c in out["cells"]:
            c["utilization"] = round(c["load_min"] / self.shift_min, 3) if self.shift_min else 0
            for j in c["jobs"]:
                j["due_date"] = j["due_date"].isoformat() if j["due_date"] else None
        return out


def box_cycle_s(cfg: Any, efficiency: float = 0.85) -> float:
    """박스 1개(공작물 BOX_CAPACITY 개) 생산 시간(초). 효율로 정지 · 미픽 손실을 반영."""
    ideal = float(cfg.get("ideal_cycle_s", 1.75)) * int(cfg.get("BOX_CAPACITY", 4))
    return ideal / max(efficiency, 0.1)


def allocate(
    demands: list[Demand], *, cycle_s: float, shift_hours: float = 8.0,
    max_cells: int = MAX_CELLS, cell_count: int | None = None, changeover_min: float = 5.0,
) -> Allocation:
    """설비 수 결정 + 설비별 작업 배정. cell_count 를 주면 그 대수로 고정."""
    warnings: list[str] = []
    shift_min = shift_hours * 60.0
    jobs: list[Job] = []
    for d in demands:
        if d.qty <= 0:
            continue
        color = color_of_item(d.item_code)
        if color is None:
            warnings.append(f"{d.item_code}: 색상 제품이 아니어서 화이트로 간주합니다.")
            color = "WHT"
        jobs.append(Job(item_code=d.item_code, color=color, qty=d.qty,
                        minutes=d.qty * cycle_s / 60.0, priority=d.priority,
                        due_date=d.due_date, ref=d.ref))
    total = sum(j.minutes for j in jobs)
    colors = {j.color for j in jobs}
    if cell_count is not None:
        k = max(1, min(max_cells, cell_count))
    else:
        need_time = math.ceil(total / shift_min) if shift_min > 0 else 1
        k = max(1, min(max_cells, max(len(colors), need_time)))
    if len(colors) > k:
        warnings.append(f"색 {len(colors)}종을 설비 {k}대로 생산: 일부 설비는 품목 전환(색 교체)이 "
                        f"필요합니다(전환 {changeover_min:.0f}분/회).")

    # 3) 긴 색은 남는 설비로 나눔(같은 색끼리 합쳐 판단)
    by_color: dict[str, list[Job]] = {}
    for j in jobs:
        by_color.setdefault(j.color, []).append(j)
    spare = max(0, k - len(colors))
    split_jobs: list[Job] = []
    for color, group in sorted(by_color.items(), key=lambda kv: -sum(j.minutes for j in kv[1])):
        minutes = sum(j.minutes for j in group)
        pieces = 1
        while spare > 0 and minutes / pieces > shift_min:
            pieces += 1
            spare -= 1
        if pieces == 1:
            split_jobs.extend(group)
            continue
        for j in group:  # 각 줄을 pieces 조각으로(박스 단위)
            base, extra = divmod(j.qty, pieces)
            for n in range(pieces):
                q = base + (1 if n < extra else 0)
                if q > 0:
                    split_jobs.append(Job(**{**asdict(j), "qty": q, "minutes": q * cycle_s / 60.0,
                                             "part": n + 1, "parts": pieces}))
        _ = color

    # 4) LPT 배정
    plans = [CellPlan(cell=n) for n in range(1, k + 1)]
    for j in sorted(split_jobs, key=lambda x: (-x.minutes, x.priority)):
        def cost(c: CellPlan, job: Job = j) -> tuple[float, int]:
            """(전환 포함 완료 시각, 같은 색을 하던 설비면 0) — 작을수록 우선."""
            co = 0.0 if c.last_color in (None, job.color) else changeover_min
            same = 0 if job.color in {x.color for x in c.jobs} else 1
            return (c.load_min + co, same)
        # 같은 색 조각이 여러 개면 서로 다른 설비로(쪼갠 목적)
        candidates = [c for c in plans if not (j.parts > 1 and any(
            x.color == j.color and x.parts > 1 and x.ref == j.ref for x in c.jobs))] or plans
        target = min(candidates, key=cost)
        co = 0.0 if target.last_color in (None, j.color) else changeover_min
        target.jobs.append(j)
        target.load_min += j.minutes + co

    # 5) 설비 안 순서 · 시각
    for c in plans:
        c.jobs.sort(key=lambda x: (x.priority, x.due_date or date.max, -x.minutes))
        t, last = 0.0, None
        for seq, j in enumerate(c.jobs, start=1):
            j.changeover_min = 0.0 if last in (None, j.color) else changeover_min
            t += j.changeover_min
            j.seq, j.start_min, j.end_min = seq, round(t, 1), round(t + j.minutes, 1)
            t = j.end_min
            last = j.color
        c.load_min = round(t, 1)
    makespan = max((c.load_min for c in plans), default=0.0)
    if makespan > shift_min:
        warnings.append(f"가용시간 {shift_hours:g}시간을 넘습니다(최대 {makespan / 60:.1f}시간). "
                        "설비를 늘리거나 수량 · 납기를 조정하세요.")
    unused = [c.cell for c in plans if not c.jobs]
    if unused:
        warnings.append(f"설비 #{', #'.join(map(str, unused))} 는 배정된 작업이 없습니다.")
    return Allocation(
        cells_used=sum(1 for c in plans if c.jobs), max_cells=max_cells, shift_min=shift_min,
        box_cycle_s=round(cycle_s, 2), boxes_per_hour=round(3600 / cycle_s, 1),
        total_min=round(total, 1), makespan_min=round(makespan, 1),
        feasible=makespan <= shift_min, cells=plans, warnings=warnings)


def job_times(start: datetime, job: dict[str, Any]) -> tuple[datetime, datetime]:
    """배정 결과(분) → 실제 시각."""
    return (start + timedelta(minutes=float(job["start_min"])),
            start + timedelta(minutes=float(job["end_min"])))


def color_names(alloc: Allocation) -> dict[int, list[str]]:
    return {c.cell: [COLORS[j.color].name_ko for j in c.jobs] for c in alloc.cells}
