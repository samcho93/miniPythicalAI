"""카메라 A: 직사각형 공작물 검출 (이진화 → 윤곽 → minAreaRect → 월드 좌표 x, y, θ)."""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray

from factory_vision.calibration import Calibration

Image = NDArray[np.uint8]


@dataclass
class Detection:
    u: float  # 픽셀 중심
    v: float
    x: float  # 월드(컨베이어) 좌표 m
    y: float
    theta_deg: float  # 긴 변과 +X 의 각, (−90, 90]
    length: float
    width: float
    confidence: float
    ok: bool
    reason: str  # "" / SIZE(크기 이상·겹침) / SHAPE(직사각형 아님)
    corners_px: NDArray[np.float32]


class PickDetector:
    def __init__(
        self, calib: Calibration, piece_length: float, piece_width: float,
        size_tolerance: float = 0.25, min_contrast: float = 60.0,
    ) -> None:
        self.calib = calib
        self.length = piece_length
        self.width = piece_width
        self.tol = size_tolerance
        self.min_contrast = min_contrast

    def detect(self, image: Image) -> list[Detection]:
        # 컬러 영상은 채널 최댓값(HSV 의 V)으로: 어두운 벨트 위 색상 공작물(파랑 · 빨강 등)도 밝게 보임
        gray = image if image.ndim == 2 else np.asarray(image.max(axis=2), dtype=np.uint8)
        blur = cv2.GaussianBlur(gray, (5, 5), 0)
        lo, hi = np.percentile(blur, (5, 99.5))
        if hi - lo < self.min_contrast:  # 공작물 없음 또는 조명 꺼짐
            return []
        _, binary = cv2.threshold(blur, float((lo + hi) / 2), 255, cv2.THRESH_BINARY)
        contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        h, w = gray.shape
        px_per_m = self._pixels_per_meter(w, h)
        min_area = 0.25 * self.length * self.width * px_per_m**2
        out: list[Detection] = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < min_area:
                continue
            bx, by, bw, bh = cv2.boundingRect(contour)
            if bx <= 1 or by <= 1 or bx + bw >= w - 1 or by + bh >= h - 1:
                continue  # 화면 가장자리에 걸린 것은 다음 프레임에서 처리
            rect = cv2.minAreaRect(contour)
            (cu, cv_), (rw, rh), _angle = rect
            corners = np.asarray(cv2.boxPoints(rect), dtype=np.float32)
            world = self.calib.to_world(corners.astype(np.float64))
            e1, e2 = world[1] - world[0], world[2] - world[1]
            l1, l2 = float(np.hypot(*e1)), float(np.hypot(*e2))
            long_edge, length, width = (e1, l1, l2) if l1 >= l2 else (e2, l2, l1)
            theta = math.degrees(math.atan2(long_edge[1], long_edge[0]))
            theta = (theta + 90.0) % 180.0 - 90.0
            if theta == -90.0:
                theta = 90.0
            center = world.mean(axis=0)
            rectangularity = float(area / max(rw * rh, 1e-6))
            size_err = max(abs(length - self.length) / self.length,
                           abs(width - self.width) / self.width)
            reason = "SIZE" if size_err > self.tol else ("SHAPE" if rectangularity < 0.85 else "")
            confidence = max(0.0, min(1.0, rectangularity)) * max(0.0, 1.0 - size_err)
            out.append(Detection(
                u=float(cu), v=float(cv_), x=float(center[0]), y=float(center[1]),
                theta_deg=float(theta), length=length, width=width,
                confidence=round(confidence, 3), ok=reason == "", reason=reason,
                corners_px=corners,
            ))
        return out

    def _pixels_per_meter(self, w: int, h: int) -> float:
        a, b = self.calib.to_world(np.array([[0.0, h / 2], [float(w), h / 2]]))
        return w / max(float(np.hypot(*(b - a))), 1e-9)


def annotate(image: Image, items: Sequence[tuple[Detection, int | None]]) -> NDArray[np.uint8]:
    """검출 결과 오버레이(박스, 각도, ID). items = (검출, 트랙 ID 또는 None)."""
    out = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR) if image.ndim == 2 else image.copy()
    for det, track_id in items:
        color = (80, 220, 80) if det.ok else (60, 60, 230)
        cv2.polylines(out, [det.corners_px.astype(np.int32)], True, color, 2, cv2.LINE_AA)
        label = f"#{track_id} " if track_id is not None else ""
        label += f"{det.theta_deg:.0f}deg" if det.ok else det.reason
        cv2.putText(out, label, (int(det.u) - 28, int(det.v) - 26), cv2.FONT_HERSHEY_SIMPLEX,
                    0.42, color, 1, cv2.LINE_AA)
    return np.asarray(out, dtype=np.uint8)
