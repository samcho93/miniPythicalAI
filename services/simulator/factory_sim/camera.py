"""가상 카메라 프레임(합성 이미지). 카메라 A = 공작물 검출용, 카메라 B = 예지보전 비전용.

실제 산업용 카메라 영상에 가깝게: 벨트 직물 질감(엔코더와 함께 이동), 링 조명의 주변 감광,
공작물의 그림자 · 모서리 하이라이트 · 표면 얼룩, 렌즈 초점 흐림, 센서 잡음(산탄 + 읽기 잡음)을 넣습니다.
검출 알고리즘(이진화 → 윤곽 → minAreaRect)은 이 효과가 있어도 동작해야 합니다(tests/test_vision.py).
"""

from functools import lru_cache
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

Image = NDArray[np.uint8]
FloatImg = NDArray[np.float32]


def world_to_pixel_scale(cam: dict[str, Any]) -> tuple[float, float, float]:
    """(x0, y0, px/m). 이미지 u = (x − x0)·s, v = (y − y0)·s (왜곡 없는 수직 하향 카메라 가정)."""
    (x0, x1), (y0, _y1) = cam["fov_x"], cam["fov_y"]
    width = cam["image_size"][0]
    return float(x0), float(y0), width / (x1 - x0)


def _f32(a: Any) -> FloatImg:
    out: FloatImg = np.asarray(a, dtype=np.float32)
    return out


@lru_cache(maxsize=8)
def _fabric(h: int, w: int, seed: int = 11) -> FloatImg:
    """벨트 직물 질감(세로 방향 주기 텍스처, −1~1). 가로로 이어 붙일 수 있게 폭 w 로 순환."""
    rng = np.random.default_rng(seed)
    base = rng.normal(0, 1, (h, w)).astype(np.float32)
    weave = _f32(cv2.GaussianBlur(base, (0, 0), sigmaX=2.2, sigmaY=0.7))
    fine = _f32(cv2.GaussianBlur(base, (0, 0), 0.6))
    u = np.arange(w, dtype=np.float32)[None, :]
    v = np.arange(h, dtype=np.float32)[:, None]
    twill = 0.35 * np.sin(2 * np.pi * (u + v) / 6.0)
    tex = 0.6 * weave / (weave.std() + 1e-6) + 0.3 * fine / (fine.std() + 1e-6) + twill
    return (tex / np.abs(tex).max()).astype(np.float32)


@lru_cache(maxsize=8)
def _vignette(h: int, w: int, strength: float) -> FloatImg:
    """링 조명 + 렌즈 주변 감광(가운데 1.0 → 모서리 1 − strength)."""
    u = (np.arange(w, dtype=np.float32) - w / 2) / (w / 2)
    v = (np.arange(h, dtype=np.float32) - h / 2) / (h / 2)
    r2 = u[None, :] ** 2 * 0.7 + v[:, None] ** 2 * 0.9
    return (1.0 - strength * np.clip(r2, 0, 1.6) / 1.6).astype(np.float32)


_NOISE_BANK: dict[tuple[int, ...], FloatImg] = {}


def _unit_noise(shape: tuple[int, ...], rng: np.random.Generator) -> FloatImg:
    """표준정규 잡음: 미리 만든 몇 장 중 하나를 무작위로 골라 행 방향으로 굴림.

    매 프레임 새로 만드는 것보다 수 배 빠릅니다(설비 4대 실시간 시뮬레이션)."""
    bank = _NOISE_BANK.get(shape)
    if bank is None:
        bank = np.random.default_rng(20261122).standard_normal((4, *shape), dtype=np.float32)
        _NOISE_BANK[shape] = bank
    k = int(rng.integers(0, len(bank)))
    return np.roll(bank[k], int(rng.integers(0, shape[0])), axis=0)


def _sensor_noise(img: FloatImg, rng: np.random.Generator, read: float = 2.2) -> FloatImg:
    """산탄 잡음(밝기에 비례) + 읽기 잡음."""
    shot = _unit_noise(img.shape, rng) * np.sqrt(np.clip(img, 0, None) * 0.08)
    return img + shot + _unit_noise(img.shape, rng) * np.float32(read)


def _rect_points(cx: float, cy: float, length: float, width: float, theta: float) -> NDArray[Any]:
    pts = cv2.boxPoints(((cx, cy), (length, width), theta))
    return np.round(pts * 16).astype(np.int32)


def render_camera_a(
    cam: dict[str, Any], piece_cfg: dict[str, Any], pieces: list[tuple[float, float, float]],
    light_on: bool, rng: np.random.Generator, belt_travel_m: float = 0.0,
    color_bgr: tuple[int, int, int] | None = None,
) -> Image:
    """벨트 위 공작물(x, y, theta_deg)을 그린 프레임.

    color_bgr 가 없으면 그레이스케일(흰 공작물), 있으면 컬러(BGR) 프레임 — 색상 제품 생산용.
    """
    w, h = cam["image_size"]
    x0, y0, s = world_to_pixel_scale(cam)
    light = 1.0 if light_on else 0.38

    # 1) 벨트: 어두운 직물 + 이동(엔코더) + 미세한 얼룩
    tex = _fabric(h, w)
    shift = int(round(belt_travel_m * s)) % w
    belt = 40.0 + 5.5 * np.roll(tex, shift, axis=1)
    img = belt.astype(np.float32)

    # 2) 공작물: 그림자(조명 좌상단 → 우하단으로 약간) → 몸체(면 밝기 기울기 + 개체별 차이) → 모서리
    length, width = piece_cfg["length"] * s, piece_cfg["width"] * s
    shadow = np.zeros((h, w), np.float32)
    body = np.zeros((h, w), np.float32)
    edge = np.zeros((h, w), np.float32)
    for i, (x, y, theta) in enumerate(pieces):
        if not (cam["fov_x"][0] - 0.05 <= x <= cam["fov_x"][1] + 0.05):
            continue
        u, v = (x - x0) * s, (y - y0) * s
        cv2.fillPoly(shadow, [_rect_points(u + 3.0, v + 3.5, length, width, theta)], 1.0,
                     cv2.LINE_AA, shift=4)
        tone = 0.94 + 0.06 * ((hash((round(x, 2), i)) % 97) / 97.0)
        cv2.fillPoly(body, [_rect_points(u, v, length, width, theta)], tone, cv2.LINE_AA, shift=4)
        cv2.polylines(edge, [_rect_points(u, v, length - 2, width - 2, theta)], True, 1.0, 1,
                      cv2.LINE_AA, shift=4)
    shadow = _f32(cv2.GaussianBlur(shadow, (0, 0), 3.0))
    img *= 1.0 - 0.45 * shadow
    gx = np.linspace(1.03, 0.95, w, dtype=np.float32)[None, :]  # 면 밝기 기울기(조명 방향)
    face = 212.0 * body * gx + 10.0 * cv2.GaussianBlur(tex, (0, 0), 1.5) * body
    img = _f32(img * (1.0 - np.clip(body, 0, 1)) + face)
    img += 22.0 * edge * (body > 0.5)  # 모서리 반사

    # 3) 컬러 카메라: 벨트(무채색)는 그대로, 공작물 면만 제품 색으로 물들임(흰색 = 원래 밝기)
    if color_bgr is not None:
        tint = np.asarray(color_bgr, np.float32) / 255.0
        mask = np.clip(body, 0, 1)[..., None]
        img = _f32(img[..., None] * (1.0 - mask + mask * tint[None, None, :]))

    # 4) 조명 · 렌즈: 주변 감광, 초점 흐림, 센서 잡음, 양자화
    vig = _vignette(h, w, 0.22)
    img *= (vig[..., None] if img.ndim == 3 else vig) * light
    img = _f32(cv2.GaussianBlur(img, (0, 0), 0.75))
    img = _sensor_noise(img, rng)
    return np.clip(img, 0, 255).astype(np.uint8)


# ------------------------------------------------------------------ 카메라 B (예지보전)
BELT_PX_PER_MM = 4.0


def render_belt(size: tuple[int, int], offset_mm: float, rng: np.random.Generator) -> Image:
    """벨트 가장자리 영상: 알루미늄 프레임(밝음) 사이 벨트(어두운 직물)의 좌우 치우침 = 사행."""
    w, h = size
    frame = 165.0 + 12.0 * np.linspace(-1, 1, w, dtype=np.float32)[None, :] ** 2
    img = _f32(np.repeat(frame, h, axis=0))
    img += 6.0 * np.sin(np.arange(w, dtype=np.float32) / 3.0)[None, :]  # 프로파일 홈 반사
    belt_w = 0.6 * w
    left = (w - belt_w) / 2 + offset_mm * BELT_PX_PER_MM
    lo, hi = max(int(round(left)), 0), min(int(round(left + belt_w)), w)
    tex = _fabric(h, w, seed=23)
    img[:, lo:hi] = 46.0 + 6.0 * tex[:, lo:hi]
    img = _f32(cv2.GaussianBlur(img, (0, 0), 0.8))
    img *= _vignette(h, w, 0.15)
    return np.clip(_sensor_noise(img, rng), 0, 255).astype(np.uint8)


def render_pad(size: tuple[int, int], contamination_pct: float, rng: np.random.Generator) -> Image:
    """흡착 패드 근접(아래에서 올려다봄): 밝은 실리콘 패드 위 어두운 얼룩 면적 = 오염도."""
    w, h = size
    img = np.full((h, w), 28.0, np.float32)
    center, radius = (w // 2, h // 2), int(min(w, h) * 0.38)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rr = np.hypot(xx - center[0], yy - center[1]) / radius
    pad = rr <= 1.0
    # 실리콘 패드: 가운데 밝고 가장자리 어두운 면 + 립(테두리)
    shade = _f32(212.0 - 30.0 * rr**2 + 10.0 * (xx - center[0]) / radius * -0.5)
    img[pad] = shade[pad]
    rim = (rr > 0.88) & pad
    img[rim] -= 25.0
    mask = np.zeros((h, w), np.uint8)
    target = contamination_pct / 100.0 * np.pi * radius**2
    covered = 0.0
    while covered < target:
        r = int(rng.integers(3, 9))
        ang, dist = rng.uniform(0, 2 * np.pi), rng.uniform(0, radius - r - 2)
        pos = (int(center[0] + dist * np.cos(ang)), int(center[1] + dist * np.sin(ang)))
        cv2.circle(mask, pos, r, 255, -1, cv2.LINE_AA)
        covered += np.pi * r * r * 0.85  # 겹침 보정
    dirt = _f32(cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (0, 0), 0.8))
    img = _f32(img * (1 - dirt) + 58.0 * dirt)
    img = _f32(cv2.GaussianBlur(img, (0, 0), 0.7))
    return np.clip(_sensor_noise(img, rng), 0, 255).astype(np.uint8)


def render_belt_wear(size: tuple[int, int], wear_pct: float, rng: np.random.Generator) -> Image:
    """벨트 표면 근접: 어두운 고무면 위 밝게 드러난 마모(직물 노출) 줄무늬 면적 = 마모율."""
    w, h = size
    img = (44.0 + 6.0 * _fabric(h, w, seed=31)).astype(np.float32)
    mask = np.zeros((h, w), np.uint8)
    target = wear_pct / 100.0 * w * h
    covered = 0.0
    local = np.random.default_rng(int(wear_pct * 10) + 7)  # 같은 마모율이면 같은 무늬(누적 마모)
    while covered < target:
        ln, th = int(local.integers(20, 70)), int(local.integers(2, 6))
        x, y = int(local.integers(0, w)), int(local.integers(0, h))
        cv2.ellipse(mask, (x, y), (ln, th), float(local.uniform(-8, 8)), 0, 360, 255, -1)
        covered += np.pi * ln * th * 0.8
    worn = _f32(cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (0, 0), 1.2))
    img = img * (1 - worn) + (118.0 + 10.0 * _fabric(h, w, seed=37)) * worn
    img *= _vignette(h, w, 0.18)
    return np.clip(_sensor_noise(img, rng), 0, 255).astype(np.uint8)


THERMAL_MIN_C, THERMAL_MAX_C = 20.0, 120.0


def render_motor_thermal(size: tuple[int, int], body_c: float, hotspot_c: float,
                         rng: np.random.Generator) -> Image:
    """컨베이어 모터 열화상(그레이스케일 = 온도, 20~120 °C 선형). 표시할 때 색상표를 입힙니다."""
    w, h = size

    def level(c: float) -> float:
        return 255.0 * (c - THERMAL_MIN_C) / (THERMAL_MAX_C - THERMAL_MIN_C)

    img = np.full((h, w), level(24.0), np.float32)
    body = np.zeros((h, w), np.float32)
    cv2.rectangle(body, (int(w * 0.18), int(h * 0.3)), (int(w * 0.72), int(h * 0.72)), 1.0, -1)
    cv2.circle(body, (int(w * 0.8), int(h * 0.51)), int(h * 0.1), 1.0, -1)  # 축 · 커플링
    body = _f32(cv2.GaussianBlur(body, (0, 0), 4.0))
    img = img * (1 - body) + level(body_c) * body
    hot = np.zeros((h, w), np.float32)
    cv2.circle(hot, (int(w * 0.68), int(h * 0.5)), int(h * 0.09), 1.0, -1)  # 베어링 쪽
    hot = _f32(cv2.GaussianBlur(hot, (0, 0), 6.0))
    hot /= max(float(np.max(hot)), 1e-6)
    img = img + (level(hotspot_c) - level(body_c)) * hot * (hotspot_c > body_c)
    img = _f32(cv2.GaussianBlur(img, (0, 0), 1.5) + rng.normal(0, 1.0, (h, w)).astype(np.float32))
    return np.clip(img, 0, 255).astype(np.uint8)
