"""카메라 B: 예지보전 비전 (벨트 사행량, 흡착 패드 오염도)."""

import cv2
import numpy as np
from numpy.typing import NDArray

Image = NDArray[np.uint8]


def belt_offset_mm(image: Image, px_per_mm: float) -> float | None:
    """벨트(어두운 띠) 중심이 화면 중심에서 벗어난 양(mm). 벨트를 못 찾으면 None."""
    profile = image.astype(np.float32).mean(axis=0)
    lo, hi = float(np.min(profile)), float(np.max(profile))
    if hi - lo < 40:
        return None
    dark = np.flatnonzero(profile < (lo + hi) / 2)
    if dark.size < 10:
        return None
    center = (dark[0] + dark[-1] + 1) / 2
    return float((center - image.shape[1] / 2) / px_per_mm)


def pad_contamination_pct(image: Image) -> float | None:
    """패드(밝은 원) 영역 중 어두운 얼룩 비율(%). 패드를 못 찾으면 None."""
    blur = cv2.GaussianBlur(image, (3, 3), 0)
    _, bright = cv2.threshold(blur, 125, 255, cv2.THRESH_BINARY)
    contours, _ = cv2.findContours(bright, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    (cx, cy), radius = cv2.minEnclosingCircle(max(contours, key=cv2.contourArea))
    if radius < 10:
        return None
    mask = np.zeros_like(image)
    cv2.circle(mask, (int(round(cx)), int(round(cy))), int(radius * 0.94), 255, -1)
    inside = mask > 0
    return float(100.0 * np.count_nonzero(inside & (bright == 0)) / np.count_nonzero(inside))
