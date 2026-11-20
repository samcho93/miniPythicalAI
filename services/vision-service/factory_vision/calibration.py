"""카메라 보정: 픽셀 → 컨베이어(월드) 좌표 호모그래피. 절차는 docs/calibration.md.

사용 예 (기준점 4개 이상으로 보정 파일 생성):
  python -m factory_vision.calibration config/calibration/camera_a.yaml \
      --pair 0,0,0.10,-0.10 --pair 480,0,0.40,-0.10 --pair 480,320,0.40,0.10 --pair 0,320,0.10,0.10
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml
from numpy.typing import NDArray

from factory_common.lineconfig import config_dir


@dataclass
class Calibration:
    homography: NDArray[np.float64]  # 3×3, 픽셀(u,v,1) → 월드(x,y,1)

    def to_world(self, points_px: NDArray[np.float64]) -> NDArray[np.float64]:
        pts = np.asarray(points_px, dtype=np.float64).reshape(-1, 1, 2)
        return np.asarray(cv2.perspectiveTransform(pts, self.homography).reshape(-1, 2))

    def to_pixel(self, points_world: NDArray[np.float64]) -> NDArray[np.float64]:
        pts = np.asarray(points_world, dtype=np.float64).reshape(-1, 1, 2)
        inv = np.linalg.inv(self.homography)
        return np.asarray(cv2.perspectiveTransform(pts, inv).reshape(-1, 2))


def compute_homography(
    pixel_points: list[tuple[float, float]], world_points: list[tuple[float, float]]
) -> Calibration:
    if len(pixel_points) < 4 or len(pixel_points) != len(world_points):
        raise ValueError("기준점은 4쌍 이상이어야 합니다.")
    h, _ = cv2.findHomography(np.array(pixel_points, float), np.array(world_points, float))
    return Calibration(np.asarray(h, dtype=np.float64))


def load_calibration(path: str | Path) -> Calibration:
    p = Path(path)
    if not p.is_absolute() and not p.exists():
        p = config_dir().parent / p
    with p.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return Calibration(np.array(data["homography"], dtype=np.float64))


def save_calibration(path: str | Path, calib: Calibration, note: str) -> None:
    data = {"note": note, "homography": [[float(v) for v in row] for row in calib.homography]}
    with Path(path).open("w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="기준점으로 카메라 보정 파일을 만듭니다.")
    parser.add_argument("output")
    parser.add_argument("--pair", action="append", required=True, help="u,v,x,y (픽셀, 미터)")
    parser.add_argument("--note", default="수동 보정")
    args = parser.parse_args()
    pairs = [tuple(float(v) for v in p.split(",")) for p in args.pair]
    calib = compute_homography([(p[0], p[1]) for p in pairs], [(p[2], p[3]) for p in pairs])
    save_calibration(args.output, calib, args.note)
    print(f"저장: {args.output}")


if __name__ == "__main__":
    main()
