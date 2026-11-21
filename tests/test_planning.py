"""생산계획 → 설비 배정 휴리스틱(factory_common.planning)."""

from datetime import date

from factory_common.cells import product_code
from factory_common.planning import Demand, allocate

CYCLE = 8.0  # 초/박스 → 450박스/시간


def jobs_of(alloc, cell):  # type: ignore[no-untyped-def]
    return next(c for c in alloc.cells if c.cell == cell).jobs


def test_one_color_per_cell_and_cells_follow_colors() -> None:
    demands = [Demand(product_code("RED"), 100), Demand(product_code("BLU"), 60),
               Demand(product_code("YEL"), 40)]
    a = allocate(demands, cycle_s=CYCLE, shift_hours=8)
    assert a.cells_used == 3 and a.feasible  # 색 3종 → 3대
    for c in a.cells:
        assert len({j.color for j in c.jobs}) == 1  # 설비 1대 = 한 색
    assert sum(j.qty for c in a.cells for j in c.jobs) == 200
    assert a.boxes_per_hour == 450.0


def test_more_colors_than_cells_uses_changeover() -> None:
    demands = [Demand(product_code(c), 30) for c in ("WHT", "RED", "YEL", "GRN", "BLU")]
    a = allocate(demands, cycle_s=CYCLE, shift_hours=8, changeover_min=5)
    assert a.cells_used == 4
    shared = [c for c in a.cells if len(c.jobs) > 1]
    assert len(shared) == 1 and shared[0].jobs[1].changeover_min == 5
    assert shared[0].jobs[1].start_min == shared[0].jobs[0].end_min + 5
    assert any("품목 전환" in w for w in a.warnings)


def test_long_single_color_is_split_across_spare_cells() -> None:
    # 9000박스 × 8초 = 20시간 → 가용 8시간 설비 3대로 나눔
    a = allocate([Demand(product_code("RED"), 9000, ref="PP-1")], cycle_s=CYCLE, shift_hours=8)
    assert a.cells_used == 3
    qtys = sorted(j.qty for c in a.cells for j in c.jobs)
    assert sum(qtys) == 9000 and qtys == [3000, 3000, 3000]
    assert a.feasible


def test_fixed_cell_count_and_infeasible_warning() -> None:
    a = allocate([Demand(product_code("RED"), 5000), Demand(product_code("BLU"), 5000)],
                 cycle_s=CYCLE, shift_hours=8, cell_count=1)
    assert a.cells_used == 1 and not a.feasible
    assert any("가용시간" in w for w in a.warnings)


def test_order_within_cell_by_priority_then_due() -> None:
    demands = [Demand(product_code("RED"), 20, priority=3, due_date=date(2026, 12, 3)),
               Demand(product_code("RED"), 20, priority=1, due_date=date(2026, 12, 5)),
               Demand(product_code("RED"), 20, priority=3, due_date=date(2026, 12, 1))]
    a = allocate(demands, cycle_s=CYCLE, cell_count=1)
    js = jobs_of(a, 1)
    assert [j.priority for j in js] == [1, 3, 3]
    assert js[1].due_date == date(2026, 12, 1)
    assert [j.seq for j in js] == [1, 2, 3] and js[0].start_min == 0
    d = a.to_dict()
    assert d["cells"][0]["utilization"] > 0 and d["cells"][0]["jobs"][0]["due_date"]
