"""5단계: 합성 영상 기반 비전 회귀 테스트(검출 정확도 지표) — 시뮬레이션 검증."""

import math

import numpy as np
import pytest

from factory_common.lineconfig import load_line_config
from factory_sim.camera import BELT_PX_PER_MM, render_belt, render_camera_a, render_pad
from factory_vision.calibration import compute_homography, load_calibration
from factory_vision.pdm_vision import belt_offset_mm, pad_contamination_pct
from factory_vision.pick_detector import PickDetector
from factory_vision.tracker import ConveyorTracker


def angle_diff(a: float, b: float) -> float:
    d = (a - b + 90) % 180 - 90
    return abs(d)


@pytest.fixture(scope="module")
def setup() -> tuple[dict, dict, PickDetector]:
    cfg = load_line_config()
    cam, piece = cfg["camera_a"], cfg["workpiece"]
    det = PickDetector(load_calibration(cam["calibration"]), piece["length"], piece["width"])
    return cam, piece, det


def test_detection_accuracy_metrics(setup: tuple[dict, dict, PickDetector]) -> None:
    """무작위 200장: 위치 오차 평균 < 1mm, 각도 오차 평균 < 1°, 검출률 ≥ 99%."""
    cam, piece, det = setup
    rng = np.random.default_rng(1)
    pos_err, ang_err, found, total = [], [], 0, 0
    for _ in range(200):
        x = rng.uniform(0.15, 0.35)
        y = rng.uniform(-0.055, 0.055)
        theta = rng.uniform(-89.9, 89.9)
        img = render_camera_a(cam, piece, [(x, y, theta)], True, rng)
        dets = [d for d in det.detect(img) if d.ok]
        total += 1
        if len(dets) == 1:
            found += 1
            pos_err.append(math.hypot(dets[0].x - x, dets[0].y - y))
            ang_err.append(angle_diff(dets[0].theta_deg, theta))
    recall = found / total
    print(f"\n[비전 지표] 검출률 {recall:.3f}, 위치 오차 평균 {np.mean(pos_err)*1000:.3f} mm "
          f"(최대 {np.max(pos_err)*1000:.3f}), 각도 오차 평균 {np.mean(ang_err):.3f}° "
          f"(최대 {np.max(ang_err):.3f})")
    assert recall >= 0.99
    assert np.mean(pos_err) < 0.001 and np.max(pos_err) < 0.003
    assert np.mean(ang_err) < 1.0 and np.max(ang_err) < 3.0


def test_overlap_and_size_rejected(setup: tuple[dict, dict, PickDetector]) -> None:
    cam, piece, det = setup
    rng = np.random.default_rng(2)
    overlap = render_camera_a(cam, piece, [(0.25, 0.0, 0.0), (0.27, 0.01, 60.0)], True, rng)
    dets = det.detect(overlap)
    assert len(dets) == 1 and not dets[0].ok and dets[0].reason == "SIZE"
    big = dict(piece, length=piece["length"] * 1.6)
    oversized = render_camera_a(cam, big, [(0.25, 0.0, 10.0)], True, rng)
    assert [d.reason for d in det.detect(oversized)] == ["SIZE"]


def test_no_detection_without_light_or_parts(setup: tuple[dict, dict, PickDetector]) -> None:
    cam, piece, det = setup
    rng = np.random.default_rng(3)
    assert det.detect(render_camera_a(cam, piece, [], True, rng)) == []


def test_tracker_compensates_conveyor_motion(setup: tuple[dict, dict, PickDetector]) -> None:
    cam, piece, det = setup
    rng = np.random.default_rng(4)
    cpm = 10000.0
    tracker = ConveyorTracker(cpm)
    x0, y, theta = 0.15, 0.02, 30.0
    confirmed = []
    for k in range(6):  # 벨트가 프레임당 16mm 이동
        enc = k * 160
        img = render_camera_a(cam, piece, [(x0 + enc / cpm, y, theta)], True, rng)
        c, _ = tracker.update(det.detect(img), enc)
        confirmed += c
    assert len(tracker.tracks) == 1 and len(confirmed) == 1
    later = 5000  # 0.5m 이동 후 예측 위치
    assert abs(tracker.tracks[0].x_at(later, cpm) - (x0 + later / cpm)) < 0.0015


def test_homography_from_reference_points() -> None:
    calib = compute_homography([(0, 0), (480, 0), (480, 320), (0, 320)],
                               [(0.10, -0.10), (0.40, -0.10), (0.40, 0.10), (0.10, 0.10)])
    w = calib.to_world(np.array([[240.0, 160.0]]))[0]
    assert abs(w[0] - 0.25) < 1e-6 and abs(w[1]) < 1e-6
    assert np.allclose(calib.to_pixel(np.array([[0.25, 0.0]]))[0], [240, 160])


@pytest.mark.parametrize("offset", [-6.0, -2.0, 0.0, 1.5, 5.0])
def test_belt_offset_measurement(offset: float) -> None:
    img = render_belt((320, 240), offset, np.random.default_rng(5))
    measured = belt_offset_mm(img, BELT_PX_PER_MM)
    assert measured is not None and abs(measured - offset) < 0.3


@pytest.mark.parametrize("pct", [1.0, 10.0, 25.0])
def test_pad_contamination_measurement(pct: float) -> None:
    img = render_pad((320, 240), pct, np.random.default_rng(6))
    measured = pad_contamination_pct(img)
    # 합성 영상의 얼룩 겹침 보정이 근사라 ±4%p(또는 ±35%) 허용
    assert measured is not None and abs(measured - pct) < max(4.0, 0.35 * pct)


@pytest.mark.parametrize("pct", [3.0, 10.0, 25.0])
def test_belt_wear_measurement(pct: float) -> None:
    from factory_sim.camera import render_belt_wear
    from factory_vision.pdm_vision import belt_wear_pct

    measured = belt_wear_pct(render_belt_wear((320, 240), pct, np.random.default_rng(8)))
    assert measured is not None and abs(measured - pct) < max(3.0, 0.3 * pct)


@pytest.mark.parametrize("hot", [35.0, 60.0, 90.0])
def test_motor_thermal_hotspot(hot: float) -> None:
    from factory_sim.camera import render_motor_thermal
    from factory_vision.pdm_vision import motor_hotspot_c

    measured = motor_hotspot_c(render_motor_thermal((320, 240), 33.0, hot, np.random.default_rng(9)))
    assert measured is not None and abs(measured - hot) < 3.0


def test_pdm_purposes_are_configurable() -> None:
    """설정한 용도만 촬영 · 측정해 센서 값으로 보인다."""
    from factory_common.bus import InProcessBus
    from factory_common.lineconfig import load_line_config, load_plc_map
    from factory_common.settings import Settings
    from factory_edge.factory import build_gateway

    cfg = load_line_config()
    cfg["camera_b"]["purposes"] = ["belt_wear", "motor_thermal", "unknown"]
    bus = InProcessBus()
    got: list[str] = []
    bus.subscribe("factory/line1/vision/pdm/+", lambda t, p: got.append(p["target"]))
    gw, cleanup = build_gateway(cfg, load_plc_map(), bus, Settings())
    try:
        for _ in range(int(11 / 0.05)):
            gw.tick(0.05)
        assert set(got) == {"belt_wear", "motor_thermal"}
        metrics = {(v.equipment_code, v.metric) for v in gw.snapshot().sensors}
        assert {("CONV-01", "belt_wear"), ("CONV-01", "motor_hotspot")} <= metrics
        assert ("CONV-01", "belt_offset") not in metrics
        assert "b" in gw.camera_jpeg
    finally:
        for c in cleanup:
            c.close() if hasattr(c, "close") else c.stop()
