"""카메라 B: 예지보전 비전. 용도(PURPOSES)는 config/line.yaml camera_b.purposes 에서 고릅니다.

벨트 사행 · 흡착 패드 오염 · 벨트 마모 · 모터 과열(열화상).
"""

from dataclasses import dataclass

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


def belt_wear_pct(image: Image) -> float | None:
    """벨트 표면 중 밝게 드러난(마모된) 면적 비율(%)."""
    blur = cv2.GaussianBlur(image, (5, 5), 0)
    if float(blur.mean()) < 5:
        return None
    worn = blur > 82
    return float(100.0 * np.count_nonzero(worn) / worn.size)


THERMAL_MIN_C, THERMAL_MAX_C = 20.0, 120.0


def motor_hotspot_c(image: Image) -> float | None:
    """열화상(그레이스케일 = 20~120 °C 선형)에서 가장 뜨거운 지점 온도(°C)."""
    blur = cv2.GaussianBlur(image, (7, 7), 0)
    peak = float(np.max(blur))
    if peak <= 0:
        return None
    return THERMAL_MIN_C + peak / 255.0 * (THERMAL_MAX_C - THERMAL_MIN_C)


def thermal_to_color(gray: Image) -> NDArray[np.uint8]:
    """열화상 그레이스케일 → 색상표(INFERNO) BGR(표시용)."""
    out: NDArray[np.uint8] = np.asarray(cv2.applyColorMap(gray, cv2.COLORMAP_INFERNO), np.uint8)
    return out


# ------------------------------------------------------------------ 카메라 B 용도
@dataclass(frozen=True)
class PdmPurpose:
    """예지보전 카메라 용도: 무엇을 찍어(target) 어떤 값(metric)을 재는지."""

    key: str
    label: str
    role: str  # 감시 대상 설비 역할(factory_common.cells: CONV / DELTA)
    metric: str  # 센서 값 · 특징 이름
    metric_key: str  # vision_pdm_event.metrics 의 키
    unit: str
    thermal: bool = False


PURPOSES: dict[str, PdmPurpose] = {
    p.key: p for p in (
        PdmPurpose("belt_tracking", "벨트 사행", "CONV", "belt_offset", "belt_offset_mm", "mm"),
        PdmPurpose("pad_inspection", "흡착 패드 오염", "DELTA", "pad_contamination",
                   "pad_contamination_pct", "%"),
        PdmPurpose("belt_wear", "벨트 마모", "CONV", "belt_wear", "belt_wear_pct", "%"),
        PdmPurpose("motor_thermal", "모터 과열(열화상)", "CONV", "motor_hotspot",
                   "motor_hotspot_c", "°C", thermal=True),
    )
}


def analyze(purpose: str, image: Image, belt_px_per_mm: float = 4.0) -> float | None:
    """용도별 측정값. 알 수 없는 용도면 ValueError."""
    if purpose == "belt_tracking":
        return belt_offset_mm(image, belt_px_per_mm)
    if purpose == "pad_inspection":
        return pad_contamination_pct(image)
    if purpose == "belt_wear":
        return belt_wear_pct(image)
    if purpose == "motor_thermal":
        return motor_hotspot_c(image)
    raise ValueError(f"알 수 없는 예지보전 카메라 용도: {purpose}")
