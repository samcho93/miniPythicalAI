"""무작위 유지보수 포인트(시뮬레이터 전용): 설정(config/line.yaml maintenance_sim)에 따라
설비 열화를 무작위로 발생시켜, 예지보전 모델이 '탐지해야 할 사건'을 계속 만들어 냅니다.

- 발생 간격: 지수분포(평균 mean_interval_min), 최소 간격 min_gap_min, 첫 발생 first_after_min 이후
- 열화: start_severity 에서 목표 강도(max_severity 범위의 무작위)까지 ramp_min 범위의 무작위 시간에 걸쳐 증가
- 이력: fault_injection_event(source='scheduled', ramp_s, start_severity) = 학습 라벨의 출처
- 정비: MES 정비 오더가 완료(CLOSED)되면 그 설비의 진행 중 열화를 끝내고 resolved_by_mo_id 를 기록
  (resolve_on_maintenance). 정비하지 않으면 목표 강도에서 계속 유지됩니다.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from factory_common.equipment import FAULT_EQUIPMENT
from factory_common.lineconfig import LineConfig

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "seed": None,
    "first_after_min": 10.0,
    "mean_interval_min": 30.0,
    "min_gap_min": 5.0,
    "max_active": 1,
    "start_severity": 0.05,
    "max_severity": [0.4, 0.9],
    "ramp_min": [10.0, 40.0],
    "types": {k: 1.0 for k in FAULT_EQUIPMENT},
    "resolve_on_maintenance": True,
}


@dataclass
class PlannedPoint:
    fault_type: str
    severity: float
    ramp_s: float
    start_severity: float


@dataclass
class MaintenanceScheduler:
    """시뮬레이션 시각(초)으로 다음 유지보수 포인트를 정하고, 때가 되면 inject 를 부릅니다."""

    conf: dict[str, Any]
    inject: Callable[[PlannedPoint], int]  # → DB fault id
    rng: np.random.Generator = field(default_factory=np.random.default_rng)
    next_t: float | None = None
    active: set[int] = field(default_factory=set)  # 진행 중인 scheduled DB fault id
    history: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_config(cls, cfg: LineConfig, inject: Callable[[PlannedPoint], int],
                    seed: int | None = None) -> "MaintenanceScheduler":
        raw = cfg.get("maintenance_sim") or {}
        conf = {**DEFAULTS, **raw}
        conf["types"] = {k: float(v) for k, v in (raw.get("types") or DEFAULTS["types"]).items()
                         if k in FAULT_EQUIPMENT and float(v) > 0}
        s = conf["seed"] if conf["seed"] is not None else seed
        sched = cls(conf=conf, inject=inject, rng=np.random.default_rng(s))
        return sched

    @property
    def enabled(self) -> bool:
        return bool(self.conf["enabled"]) and bool(self.conf["types"])

    def _gap(self) -> float:
        mean = float(self.conf["mean_interval_min"]) * 60.0
        return max(float(self.conf["min_gap_min"]) * 60.0, float(self.rng.exponential(mean)))

    def plan(self) -> PlannedPoint:
        types = list(self.conf["types"])
        w = np.array([self.conf["types"][t] for t in types], dtype=float)
        fault_type = str(self.rng.choice(types, p=w / w.sum()))
        lo, hi = self.conf["max_severity"]
        rlo, rhi = self.conf["ramp_min"]
        return PlannedPoint(
            fault_type=fault_type,
            severity=round(float(self.rng.uniform(lo, hi)), 3),
            ramp_s=round(float(self.rng.uniform(rlo, rhi)) * 60.0, 1),
            start_severity=float(self.conf["start_severity"]),
        )

    def tick(self, t: float) -> int | None:
        """시뮬레이션 시각 t(초). 유지보수 포인트를 만들었으면 DB fault id."""
        if not self.enabled:
            return None
        if self.next_t is None:
            self.next_t = t + float(self.conf["first_after_min"]) * 60.0
        if t < self.next_t:
            return None
        if len(self.active) >= int(self.conf["max_active"]):
            self.next_t = t + 30.0  # 진행 중인 열화가 정비될 때까지 대기
            return None
        point = self.plan()
        fault_id = self.inject(point)
        self.active.add(fault_id)
        self.history.append({"fault_id": fault_id, "t": t, **point.__dict__})
        self.next_t = t + self._gap()
        return fault_id

    def resolved(self, fault_id: int) -> None:
        self.active.discard(fault_id)

    def status(self, now_t: float) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "config": {k: v for k, v in self.conf.items() if k != "seed"},
            "next_in_s": None if self.next_t is None or not self.enabled
            else max(0.0, round(self.next_t - now_t, 1)),
            "active_fault_ids": sorted(self.active),
            "generated": len(self.history),
        }
