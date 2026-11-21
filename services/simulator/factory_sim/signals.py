"""센서 신호 모델(정상 + 고장 주입). 고장 유형: imbalance, bearing, belt, vacuum_leak, pad_contamination.

값의 크기는 실제 장비를 측정한 것이 아니라 학습 파이프라인 검증용 가정 모델입니다.
"""

import math
from collections import deque
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

FAULT_TYPES = ("imbalance", "bearing", "belt", "vacuum_leak", "pad_contamination")
AMBIENT_C = 25.0


@dataclass
class Fault:
    id: int
    fault_type: str
    severity: float
    started_t: float
    end_t: float | None = None
    ramp_s: float = 0.0  # > 0 이면 열화가 서서히 진행(시작 강도 → severity 까지 선형)
    start_severity: float = 0.0

    def active(self, t: float) -> bool:
        return self.started_t <= t and (self.end_t is None or t < self.end_t)

    def level(self, t: float) -> float:
        """t 시점의 고장 강도(0~1). 램프 중이면 시작 강도에서 목표 강도로 증가."""
        if not self.active(t):
            return 0.0
        if self.ramp_s <= 0:
            return self.severity
        a = min(1.0, (t - self.started_t) / self.ramp_s)
        return self.start_severity + (self.severity - self.start_severity) * a


class SensorModel:
    def __init__(self, rng: np.random.Generator, sample_rate: int, window_s: float) -> None:
        self.rng = rng
        self.fs = sample_rate
        self.n = int(sample_rate * window_s)
        self.conv_temp = AMBIENT_C + 5
        self.delta_temp = AMBIENT_C + 5
        self.conv_current = 0.2
        self.delta_current = 0.8
        self.vacuum = 0.0  # 현재 게이지 값(kPa, 음수)
        self.vacuum_hold = -70.0  # 최근 파지 시 진공도
        self.air_pressure = 0.60
        self.air_ok = True
        self.vib_rms = 0.02
        self.belt_offset_mm = 0.0
        self.pad_contamination = 1.0
        self.belt_wear_pct = 3.0
        self.motor_hotspot_c = AMBIENT_C + 8
        self.picks: deque[bool] = deque(maxlen=20)
        self._phase = 0.0

    # --- 주기 갱신 -------------------------------------------------------------
    def step(
        self, dt: float, t: float, conv_running: bool, delta_moving: bool, vacuum_on: bool,
        sev: dict[str, float],
    ) -> None:
        noise = self.rng.normal
        load = 1.0 if conv_running else 0.0
        belt, bearing, imbalance = sev["belt"], sev["bearing"], sev["imbalance"]
        leak, pad = sev["vacuum_leak"], sev["pad_contamination"]

        target_i = 0.2 + 1.2 * load * (1 + 0.12 * imbalance + 0.25 * belt)
        ripple = 0.15 * belt * load * math.sin(2 * math.pi * 3.0 * t)
        self.conv_current = target_i + ripple + noise(0, 0.02)
        target_temp = AMBIENT_C + 8 + 10 * load + 14 * bearing * load + 4 * belt * load
        self.conv_temp += (target_temp - self.conv_temp) * dt / 40.0 + noise(0, 0.01)

        self.delta_current = 0.8 + (1.0 if delta_moving else 0.0) + noise(0, 0.03)
        target_dt = AMBIENT_C + 8 + (6 if delta_moving else 3)
        self.delta_temp += (target_dt - self.delta_temp) * dt / 60.0 + noise(0, 0.01)

        full = -70.0 * (1 - 0.6 * leak) * (1 - 0.3 * pad)
        tau = 0.04 + 0.12 * pad
        goal = full if vacuum_on else 0.0
        self.vacuum += (goal - self.vacuum) * min(1.0, dt / tau) + noise(0, 0.3 + 1.5 * pad)

        self.air_pressure = (0.60 if self.air_ok else 0.30) - 0.03 * leak + noise(0, 0.003)
        self.belt_offset_mm = 0.4 * math.sin(2 * math.pi * t / 37.0) * load + 6.0 * belt
        self.pad_contamination = 1.0 + 30.0 * pad
        self.belt_wear_pct = 3.0 + 22.0 * belt
        # 베어링 결함 · 불균형은 모터 축 쪽 국부 발열(열화상 핫스팟)로 먼저 나타남
        self.motor_hotspot_c = self.conv_temp + 2.0 + (18.0 * bearing + 6.0 * imbalance) * load

    def pick_fail_probability(self, sev: dict[str, float]) -> float:
        return min(0.9, 0.005 + 0.45 * sev["vacuum_leak"] + 0.25 * sev["pad_contamination"])

    def record_pick(self, ok: bool) -> None:
        self.picks.append(ok)
        self.vacuum_hold = self.vacuum

    @property
    def pick_fail_rate(self) -> float:
        if not self.picks:
            return 0.0
        return 100.0 * sum(1 for ok in self.picks if not ok) / len(self.picks)

    # --- 진동 파형 -------------------------------------------------------------
    def vibration_window(self, conv_running: bool, sev: dict[str, float]) -> NDArray[np.float32]:
        """컨베이어 모터 가속도 파형 1윈도우(g). 회전 25Hz 가정."""
        t = np.arange(self.n) / self.fs
        rng = self.rng
        if not conv_running:
            wave = rng.normal(0, 0.02, self.n)
        else:
            f_r = 25.0
            ph = self._phase
            a1 = 0.20 * (1 + 4.0 * sev["imbalance"])
            wave = a1 * np.sin(2 * np.pi * f_r * t + ph) + 0.06 * np.sin(2 * np.pi * 2 * f_r * t)
            wave += rng.normal(0, 0.05, self.n)
            if sev["bearing"] > 0:  # 외륜 결함: 87Hz 주기 충격이 600Hz 공진을 여기
                period = int(self.fs / 87.0)
                k = np.arange(self.n) % period
                burst = np.exp(-k / (0.0015 * self.fs)) * np.sin(2 * np.pi * 600.0 * k / self.fs)
                wave += 0.9 * sev["bearing"] * burst
            if sev["belt"] > 0:  # 벨트 이상: 저주파 변조 + 12Hz 성분
                wave *= 1 + 0.5 * sev["belt"] * np.sin(2 * np.pi * 3.0 * t)
                wave += 0.25 * sev["belt"] * np.sin(2 * np.pi * 12.0 * t)
            self._phase = float((ph + 2 * np.pi * f_r * self.n / self.fs) % (2 * np.pi))
        self.vib_rms = float(np.sqrt(np.mean(wave**2)))
        return wave.astype(np.float32)
