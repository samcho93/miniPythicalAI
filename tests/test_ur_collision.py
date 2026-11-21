"""UR3 적재 사이클 충돌 점검(시뮬레이션 검증).

시뮬레이터의 실제 UR 동작(Motion 보간)을 적재함 단마다 끝까지 재생하면서
- 들고 가는 박스 ↔ 적재함 벽 · 이미 쌓인 박스 · 델타 프레임 · 작업대
- UR 링크(관절 사이 선분, 반경 3 cm) ↔ 적재함 벽 · 델타 프레임 · 작업대
가 겹치지 않는지 축 정렬 상자(AABB)로 확인합니다. 장면(web/src/twin)의 기구 치수와 같은 값을 씁니다.
"""

import numpy as np

from factory_common.lineconfig import load_line_config, load_plc_map
from factory_sim.kinematics import ALPHA, _dh
from factory_sim.world import FactorySim, ur_clear_z

Box = tuple[float, float, float, float, float, float]  # x0, x1, y0, y1, z0, z1
LINK_R = 0.03
WALL = 0.005


def overlap(a: Box, b: Box) -> bool:
    return a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3] and a[4] < b[5] and b[4] < a[5]


def test_ur_cycle_has_no_collisions() -> None:
    cfg = load_line_config()
    sim = FactorySim(cfg, load_plc_map(), seed=1)
    ur = sim.ur
    box, crate, delta = cfg["box"], cfg["crate"], cfg["delta"]
    bx, by, bh = box["size"]
    cx, cy = crate["pos"]
    csx, csy, csz = crate["size"]
    cz0 = crate["floor_z"] - WALL  # 적재함 바닥판 아랫면
    walls: list[Box] = [
        (cx - csx / 2, cx + csx / 2, cy + csy / 2 - WALL, cy + csy / 2, cz0, cz0 + csz),
        (cx - csx / 2, cx + csx / 2, cy - csy / 2, cy - csy / 2 + WALL, cz0, cz0 + csz),
        (cx + csx / 2 - WALL, cx + csx / 2, cy - csy / 2, cy + csy / 2, cz0, cz0 + csz),
        (cx - csx / 2, cx - csx / 2 + WALL, cy - csy / 2, cy + csy / 2, cz0, cz0 + csz),
    ]
    # 델타 캔틸레버 프레임 윗부분(Scene.tsx DeltaRobot 과 같은 치수 + 여유)
    dx, _, dz = delta["base"]
    conv = cfg["conveyor"]
    y_front = conv["y_center"] - conv["width"] / 2 - 0.06
    y_back = box["station_pos"][1] + by / 2 + 0.03
    z_top = dz + 0.075
    delta_frame: Box = (dx - 0.245, dx + 0.245, y_front - 0.015, y_back + 0.015, z_top - 0.05, z_top + 0.015)

    def link_points(q: np.ndarray) -> list[np.ndarray]:
        t = ur.kin.base.copy()
        pts = [t[:3, 3].copy()]
        for i in range(6):
            t = t @ _dh(float(q[i]), ur.kin.d[i], ur.kin.a[i], ALPHA[i])
            pts.append(t[:3, 3].copy())
        return pts

    assert ur_clear_z(cfg) - bh > cz0 + csz  # 이송 높이에서 박스 바닥이 적재함 테두리 위
    problems: set[str] = set()
    dt = 0.02
    for level in range(cfg.crate_capacity):
        ur._begin(level)
        holding = False
        while ur.motion.busy:
            tags = ur.motion.step(dt)
            holding = (holding or "gripped" in tags) and "released" not in tags
            q = ur.motion.pos
            tcp = ur.kin.fk(q)[:3, 3]
            if holding:
                held: Box = (tcp[0] - bx / 2, tcp[0] + bx / 2, tcp[1] - by / 2, tcp[1] + by / 2,
                             tcp[2] - bh, tcp[2])
                for i, w in enumerate(walls):
                    if overlap(held, w):
                        problems.add(f"단 {level}: 박스-적재함 벽{i}")
                for n in range(level):  # 이미 쌓인 박스(1 mm 여유)
                    z0 = crate["floor_z"] + n * bh
                    stack: Box = (cx - bx / 2, cx + bx / 2, cy - by / 2, cy + by / 2, z0, z0 + bh - 1e-3)
                    if overlap(held, stack):
                        problems.add(f"단 {level}: 박스-쌓인 박스")
                if overlap(held, delta_frame):
                    problems.add(f"단 {level}: 박스-델타 프레임")
            pts = link_points(q)
            for i in range(1, 6):
                for k in range(9):
                    p = pts[i] + (pts[i + 1] - pts[i]) * k / 8
                    lb: Box = (p[0] - LINK_R, p[0] + LINK_R, p[1] - LINK_R, p[1] + LINK_R,
                               p[2] - LINK_R, p[2] + LINK_R)
                    if any(overlap(lb, w) for w in walls):
                        problems.add(f"단 {level}: 링크{i}-적재함 벽")
                    if overlap(lb, delta_frame):
                        problems.add(f"단 {level}: 링크{i}-델타 프레임")
                    if p[2] < LINK_R:
                        problems.add(f"단 {level}: 링크{i}-작업대")
        sim.crate_count = level + 1
    assert not problems, sorted(problems)


def test_ur_moves_vertically_into_crate() -> None:
    """적재함 진입 · 이탈은 수직 직선(툴 끝 수평 편차 2 mm 이내)."""
    cfg = load_line_config()
    sim = FactorySim(cfg, load_plc_map(), seed=1)
    ur = sim.ur
    cx, cy = cfg["crate"]["pos"]
    path = ur.line_path(ur.p_above_place, ur.p_place[0], ur.kin.ik(ur.p_above_place))
    for q in path:
        tcp = ur.kin.fk(q)[:3, 3]
        assert abs(tcp[0] - cx) < 2e-3 and abs(tcp[1] - cy) < 2e-3
