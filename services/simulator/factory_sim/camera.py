"""가상 카메라 프레임(합성 이미지). 카메라 A = 공작물 검출용, 카메라 B = 예지보전 비전용."""

from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

Image = NDArray[np.uint8]


def world_to_pixel_scale(cam: dict[str, Any]) -> tuple[float, float, float]:
    """(x0, y0, px/m). 이미지 u = (x − x0)·s, v = (y − y0)·s (왜곡 없는 수직 하향 카메라 가정)."""
    (x0, x1), (y0, _y1) = cam["fov_x"], cam["fov_y"]
    width = cam["image_size"][0]
    return float(x0), float(y0), width / (x1 - x0)


def render_camera_a(
    cam: dict[str, Any], piece_cfg: dict[str, Any], pieces: list[tuple[float, float, float]],
    light_on: bool, rng: np.random.Generator,
) -> Image:
    """벨트 위 공작물(x, y, theta_deg)을 그린 그레이스케일 프레임."""
    w, h = cam["image_size"]
    x0, y0, s = world_to_pixel_scale(cam)
    img = np.full((h, w), 38.0, dtype=np.float32)
    img += np.linspace(-4, 4, w, dtype=np.float32)[None, :]  # 조명 불균일
    level = 215.0 if light_on else 80.0
    length, width = piece_cfg["length"] * s, piece_cfg["width"] * s
    canvas = np.zeros((h, w), dtype=np.uint8)
    for x, y, theta in pieces:
        if not (cam["fov_x"][0] - 0.05 <= x <= cam["fov_x"][1] + 0.05):
            continue
        rect = (((x - x0) * s, (y - y0) * s), (length, width), theta)
        pts = cv2.boxPoints(rect)
        cv2.fillPoly(canvas, [np.round(pts * 16).astype(np.int32)], 255, cv2.LINE_AA, shift=4)
    img += canvas.astype(np.float32) * np.float32((level - 38.0) / 255.0)
    noise: NDArray[np.float64] = rng.normal(0, 3.0, size=(h, w))
    img += noise.astype(np.float32)
    return np.clip(img, 0, 255).astype(np.uint8)


BELT_PX_PER_MM = 4.0


def render_belt(size: tuple[int, int], offset_mm: float, rng: np.random.Generator) -> Image:
    """벨트 가장자리 영상. 벨트(어두움)가 프레임(밝음) 사이에서 좌우로 치우친 정도 = 사행."""
    w, h = size
    img = np.full((h, w), 170, dtype=np.float32)
    belt_w = 0.6 * w
    left = (w - belt_w) / 2 + offset_mm * BELT_PX_PER_MM
    img[:, int(round(left)) : int(round(left + belt_w))] = 45
    img += rng.normal(0, 4.0, img.shape).astype(np.float32)
    return np.clip(img, 0, 255).astype(np.uint8)


def render_pad(size: tuple[int, int], contamination_pct: float, rng: np.random.Generator) -> Image:
    """흡착 패드 근접 영상. 밝은 원(패드) 위의 어두운 얼룩 면적 = 오염도."""
    w, h = size
    img = np.full((h, w), 30, dtype=np.uint8)
    center, radius = (w // 2, h // 2), int(min(w, h) * 0.38)
    cv2.circle(img, center, radius, 200, -1, cv2.LINE_AA)
    target = contamination_pct / 100.0 * np.pi * radius**2
    covered = 0.0
    while covered < target:
        r = int(rng.integers(3, 9))
        ang, dist = rng.uniform(0, 2 * np.pi), rng.uniform(0, radius - r - 2)
        pos = (int(center[0] + dist * np.cos(ang)), int(center[1] + dist * np.sin(ang)))
        cv2.circle(img, pos, r, 60, -1, cv2.LINE_AA)
        covered += np.pi * r * r * 0.85  # 겹침 보정
    noisy = img.astype(np.float32) + rng.normal(0, 3.0, img.shape).astype(np.float32)
    return np.clip(noisy, 0, 255).astype(np.uint8)
