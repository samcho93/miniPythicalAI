"""컨베이어 트래킹: 검출 시점의 엔코더 값과 현재 값의 차이로 공작물 위치를 보정합니다.

각 트랙은 '엔코더 0 일 때의 X'(belt_x)를 기억하므로, 현재 X = belt_x + 엔코더/분해능 입니다.
벨트가 멈췄다 다시 움직여도 엔코더만 맞으면 위치가 유지됩니다.
"""

from dataclasses import dataclass

from factory_vision.pick_detector import Detection


@dataclass
class Track:
    id: int
    belt_x: float
    y: float
    theta_deg: float
    length: float
    width: float
    confidence: float
    encoder_first: int
    ok: bool
    hits: int = 1
    confirmed: bool = False

    def x_at(self, encoder: int, counts_per_m: float) -> float:
        return self.belt_x + encoder / counts_per_m


class ConveyorTracker:
    def __init__(self, counts_per_m: float, match_tolerance_m: float = 0.012,
                 confirm_hits: int = 2) -> None:
        self.cpm = counts_per_m
        self.tol = match_tolerance_m
        self.confirm_hits = confirm_hits
        self.tracks: list[Track] = []
        self._next_id = 1

    def update(
        self, detections: list[Detection], encoder: int
    ) -> tuple[list[Track], list[tuple[Detection, int]]]:
        """검출을 트랙에 연결합니다. (이번에 확정된 트랙, (검출, 트랙 ID) 목록)을 돌려줍니다."""
        offset = encoder / self.cpm
        confirmed: list[Track] = []
        matched: list[tuple[Detection, int]] = []
        for det in detections:
            belt_x = det.x - offset
            track = next(
                (t for t in self.tracks
                 if abs(t.belt_x - belt_x) < self.tol and abs(t.y - det.y) < self.tol),
                None,
            )
            if track is None:
                track = Track(
                    self._next_id, belt_x, det.y, det.theta_deg, det.length, det.width,
                    det.confidence, encoder, det.ok,
                )
                self._next_id += 1
                self.tracks.append(track)
            else:
                n = track.hits
                track.belt_x = (track.belt_x * n + belt_x) / (n + 1)
                track.y = (track.y * n + det.y) / (n + 1)
                track.theta_deg, track.confidence = det.theta_deg, det.confidence
                track.ok = track.ok and det.ok
                track.hits += 1
                if not track.confirmed and track.hits >= self.confirm_hits:
                    track.confirmed = True
                    confirmed.append(track)
            matched.append((det, track.id))
        return confirmed, matched

    def prune(self, encoder: int, x_max: float) -> list[Track]:
        """x_max 를 지난 트랙을 제거해 돌려줍니다."""
        gone = [t for t in self.tracks if t.x_at(encoder, self.cpm) > x_max]
        self.tracks = [t for t in self.tracks if t not in gone]
        return gone

    def remove(self, track_id: int) -> None:
        self.tracks = [t for t in self.tracks if t.id != track_id]
