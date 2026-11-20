"""UR3 정기구학(DH)과 수치 역기구학. 시뮬레이터가 픽·적재 자세의 관절각을 구할 때 씁니다.

웹 3D 트윈도 같은 DH 파라미터(config/line.yaml 의 ur.dh)로 링크를 그리므로
여기서 구한 관절각을 그대로 표시하면 TCP 가 박스·적재함 위치에 맞습니다.
"""

import math
from typing import Any

import numpy as np
from numpy.typing import NDArray

Vec = NDArray[np.float64]

ALPHA = (math.pi / 2, 0.0, 0.0, math.pi / 2, -math.pi / 2, 0.0)
SEED = np.array([0.0, -math.pi / 2, -math.pi / 2, -math.pi / 2, math.pi / 2, 0.0])
TOOL_DOWN = np.array([[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]])


def _dh(theta: float, d: float, a: float, alpha: float) -> Vec:
    ct, st, ca, sa = math.cos(theta), math.sin(theta), math.cos(alpha), math.sin(alpha)
    return np.array([
        [ct, -st * ca, st * sa, a * ct],
        [st, ct * ca, -ct * sa, a * st],
        [0.0, sa, ca, d],
        [0.0, 0.0, 0.0, 1.0],
    ])


class UrKinematics:
    def __init__(self, ur_cfg: dict[str, Any]) -> None:
        dh = ur_cfg["dh"]
        self.a = (0.0, dh["a2"], dh["a3"], 0.0, 0.0, 0.0)
        self.d = (dh["d1"], 0.0, 0.0, dh["d4"], dh["d5"], dh["d6"])
        self.tool = float(ur_cfg.get("tool_length", 0.0))
        yaw = math.radians(ur_cfg.get("base_yaw_deg", 0.0))
        bx, by, bz = ur_cfg["base"]
        self.base = np.array([
            [math.cos(yaw), -math.sin(yaw), 0.0, bx],
            [math.sin(yaw), math.cos(yaw), 0.0, by],
            [0.0, 0.0, 1.0, bz],
            [0.0, 0.0, 0.0, 1.0],
        ])

    def fk(self, q: Vec) -> Vec:
        """관절각 → 월드 기준 TCP 4×4 변환."""
        t = self.base.copy()
        for i in range(6):
            t = t @ _dh(float(q[i]), self.d[i], self.a[i], ALPHA[i])
        tool = np.eye(4)
        tool[2, 3] = self.tool
        return np.asarray(t @ tool)

    def _error(self, q: Vec, pos: Vec, rot: Vec) -> Vec:
        """위치 오차 + 툴 축(z) 방향 오차. 흡착 그리퍼는 툴 축 회전에 무관하므로 5자유도 구속."""
        t = self.fk(q)
        z_cur, z_des = t[:3, 2], rot[:, 2]
        w = np.cross(z_cur, z_des)
        if float(z_cur @ z_des) < 0:  # 반대 방향(180°)일 때 외적이 0 이 되는 문제 방지
            w = w + np.cross(z_cur, np.array([1.0, 0.0, 0.0])) + 1.0
        return np.concatenate([pos - t[:3, 3], w])

    def ik(self, pos: Vec, rot: Vec = TOOL_DOWN, seed: Vec | None = None) -> Vec:
        """감쇠 최소자승 수치 IK(여러 초기값 재시도). 수렴하지 못하면 ValueError."""
        local = np.linalg.inv(self.base) @ np.append(pos, 1.0)
        yaw = math.atan2(local[1], local[0])
        seeds: list[Vec] = [] if seed is None else [np.asarray(seed, dtype=float)]
        for base_yaw in (yaw, yaw + math.pi, yaw + math.pi / 2, yaw - math.pi / 2):
            for elbow in (-1.0, 1.0):
                s = SEED.copy()
                s[0], s[2] = base_yaw, elbow * math.pi / 2
                seeds.append(s)
        for s in seeds:
            q = self._solve(pos, rot, s)
            if q is not None:
                return q
        raise ValueError(f"UR IK 가 수렴하지 않았습니다: 목표 {pos.tolist()}")

    def _solve(self, pos: Vec, rot: Vec, seed: Vec) -> Vec | None:
        q = seed.astype(float).copy()
        eps, damping = 1e-6, 0.05
        for _ in range(300):
            err = self._error(q, pos, rot)
            if float(np.linalg.norm(err)) < 1e-7:
                aligned = float(self.fk(q)[:3, 2] @ rot[:, 2]) > 0.9999
                return _wrap(q) if aligned else None
            jac = np.zeros((6, 6))
            for j in range(6):
                dq = q.copy()
                dq[j] += eps
                jac[:, j] = (err - self._error(dq, pos, rot)) / eps
            step = jac.T @ np.linalg.solve(jac @ jac.T + damping**2 * np.eye(6), err)
            q += np.clip(step, -0.3, 0.3)
        return None


def _wrap(q: Vec) -> Vec:
    return np.asarray((q + math.pi) % (2 * math.pi) - math.pi)
