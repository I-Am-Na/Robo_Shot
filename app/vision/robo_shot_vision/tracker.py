"""차량 박스 추적: 번호판이 가려져도 차가 보이는 동안은 '그 차'로 기억한다.

- 프레임마다 차량 박스를 이전 추적 박스와 겹침(IoU)으로 짝짓는다. 짝이 없으면 새 추적을 만든다.
- 그 차량 박스 안에서 읽힌 번호판을 추적마다 센다. min_votes번 이상 읽힌 번호가 '이 차의 번호'다.
  → 한두 번 잘못 읽은 번호는 이 차의 번호가 되지 못한다.
- ttl초 동안 박스가 안 보인 추적은 지운다 (잠깐 놓쳤다가 다시 잡히면 같은 차로 이어진다).

파이프라인은 번호판을 못 읽은 프레임에도 '번호가 정해진 추적'의 박스로 위치를 판단해 보고를 이어 간다.
그래서 뒤차 번호판이 앞차에 가려져도, 차 박스가 보이는 동안은 이탈로 보고되지 않는다.
"""

from collections import Counter
from dataclasses import dataclass, field

from robo_shot_vision.geometry import BBox


def iou(a: BBox, b: BBox) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter == 0:
        return 0.0
    area = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / area if area > 0 else 0.0


@dataclass
class Track:
    id: int
    bbox: BBox
    last_seen: float
    votes: Counter = field(default_factory=Counter)

    def plate(self, min_votes: int) -> str | None:
        """가장 많이 읽힌 번호 (min_votes번 미만이면 아직 모름)."""
        if not self.votes:
            return None
        plate, n = self.votes.most_common(1)[0]
        return plate if n >= min_votes else None


class VehicleTracker:
    def __init__(self, iou_threshold: float = 0.3, ttl: float = 5.0, min_votes: int = 3):
        self.iou_threshold = iou_threshold
        self.ttl = ttl
        self.min_votes = min_votes
        self.tracks: list[Track] = []
        self._next_id = 1

    def update(self, boxes: list[BBox], now: float) -> list[Track]:
        """이번 프레임 차량 박스들 → 같은 순서의 추적 목록."""
        self.tracks = [t for t in self.tracks if now - t.last_seen <= self.ttl]

        # 겹침이 큰 짝부터 정한다 (차가 붙어 있어도 서로 바뀌지 않게)
        pairs = sorted(
            ((iou(box, t.bbox), bi, ti) for bi, box in enumerate(boxes) for ti, t in enumerate(self.tracks)),
            reverse=True,
        )
        matched: dict[int, Track] = {}
        used: set[int] = set()
        for score, bi, ti in pairs:
            if score < self.iou_threshold:
                break
            if bi in matched or ti in used:
                continue
            matched[bi] = self.tracks[ti]
            used.add(ti)

        result: list[Track] = []
        for bi, box in enumerate(boxes):
            track = matched.get(bi)
            if track is None:
                track = Track(id=self._next_id, bbox=box, last_seen=now)
                self._next_id += 1
                self.tracks.append(track)
            track.bbox = box
            track.last_seen = now
            result.append(track)
        return result
