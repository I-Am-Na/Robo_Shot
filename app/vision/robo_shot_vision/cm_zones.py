"""cm 기준 라인 판단 (실측 치수 + 원근 변환). geometry.LineZones 대신 쓸 수 있다 (locate 같은 모양).

각 라인 = 테이프 바깥쪽 사각형 4점(화면 픽셀, 뒤-왼 → 뒤-오 → 앞-오 → 앞-왼) + 실측 가로·세로(cm).
화면 좌표를 cm 평면으로 펴서(호모그래피) 차 위치를 cm 로 잰다.

  앞 범퍼 = 차 박스 아래 변 가운데
  뒤 범퍼 = 앞 범퍼 − 차 길이 (박스 위 변은 지붕이라 쓰지 않음)
  좌·우   = 박스 아래쪽 양 끝 (박스 높이 10% 위)

정상(is_line=True) = 앞·뒤·좌·우가 모두 테이프 바깥쪽 선에서 margin_cm 이상 안쪽.
그 외는 (라인 번호, False) — 과진입·미진입·좌우 치우침. 어느 라인에도 안 걸리면 (None, False).

numpy·cv2 없이 돌아간다 (테스트용).
"""

from dataclasses import dataclass, field

from robo_shot_vision.geometry import BBox, Point


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-12:
            raise ValueError("라인 꼭짓점 4개가 사각형이 아닙니다 (세 점이 한 줄 위).")
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def homography(src: list[Point], dst: list[Point]) -> list[float]:
    """4점 대응 → 3x3 행렬(9개, 마지막 1)."""
    a, b = [], []
    for (x, y), (u, v) in zip(src, dst):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y]); b.append(u)
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y]); b.append(v)
    return _solve(a, b) + [1.0]


def apply(h: list[float], x: float, y: float) -> Point:
    w = h[6] * x + h[7] * y + h[8]
    return (h[0] * x + h[1] * y + h[2]) / w, (h[3] * x + h[4] * y + h[5]) / w


@dataclass
class CmLine:
    line_num: int
    outer: list[Point]          # 테이프 바깥쪽 4점: 뒤-왼, 뒤-오, 앞-오, 앞-왼 (화면에서 카메라 먼 쪽이 '뒤')
    width_cm: float
    length_cm: float
    car_length_cm: float = 14.0
    margin_cm: float = 0.3
    name: str = ""
    _h: list[float] = field(default_factory=list, repr=False)

    def __post_init__(self):
        dst = [(0, 0), (self.width_cm, 0), (self.width_cm, self.length_cm), (0, self.length_cm)]
        self._h = homography(self.outer, dst)

    def measure(self, bbox: BBox) -> dict:
        """바깥쪽 선까지 여유(cm). 음수면 그만큼 선 밖."""
        x1, y1, x2, y2 = bbox
        h = y2 - y1
        _, front = apply(self._h, (x1 + x2) / 2, y2)
        lx, _ = apply(self._h, x1, y2 - 0.1 * h)
        rx, _ = apply(self._h, x2, y2 - 0.1 * h)
        rear = front - self.car_length_cm
        return {"front": self.length_cm - front, "rear": rear, "left": lx, "right": self.width_cm - rx,
                "_front_pos": front, "_center": (lx + rx) / 2}

    def judge(self, bbox: BBox) -> tuple[str, dict]:
        m = self.measure(bbox)
        if (not (-0.2 * self.width_cm <= m["_center"] <= 1.2 * self.width_cm) or m["_front_pos"] < 0
                or m["rear"] > self.length_cm):    # 구역 시작 전이거나, 뒤 범퍼까지 구역 끝을 완전히 지남
            return "outside", m
        names = {"front": "over", "rear": "short", "left": "left", "right": "right"}
        issues = [f"{names[k]} {self.margin_cm - m[k]:.1f}cm" for k in ("front", "rear", "left", "right")
                  if m[k] < self.margin_cm]
        return (" / ".join(issues) if issues else "ok"), m


class CmZones:
    """LineZones 와 같은 locate(bbox) → (line_num, is_line)."""

    def __init__(self, lines: list[CmLine]):
        if not lines:
            raise ValueError("cm 라인이 최소 1개 필요합니다.")
        self.lines = lines

    def nearest(self, bbox: BBox) -> CmLine | None:
        best, best_s = None, None
        for ln in self.lines:
            m = ln.measure(bbox)
            u, v = m["_front_pos"] / ln.length_cm, m["_center"] / ln.width_cm
            s = abs(v - 0.5) + max(0.0, -u) + max(0.0, u - 1.5)
            if best_s is None or s < best_s:
                best, best_s = ln, s
        return best

    def judge(self, bbox: BBox) -> tuple[int | None, str, dict]:
        """라인마다 실제로 판정해서, 정상 정차한 라인을 먼저 고른다. 없으면 가장 가까운 라인(진입·과진입 등)."""
        results = [(ln, *ln.judge(bbox)) for ln in self.lines]
        ok = [r for r in results if r[1] == "ok"]
        inside = [r for r in results if r[1] != "outside"]
        pick = ok or inside
        if not pick:
            ln = self.nearest(bbox)
            verdict, m = ln.judge(bbox)
            return None, verdict, m
        ln, verdict, m = min(pick, key=lambda r: self._score(r[0], bbox))
        return ln.line_num, verdict, m

    @staticmethod
    def _score(ln: "CmLine", bbox: BBox) -> float:
        m = ln.measure(bbox)
        u, v = m["_front_pos"] / ln.length_cm, m["_center"] / ln.width_cm
        return abs(v - 0.5) + max(0.0, -u) + max(0.0, u - 1.5)

    def locate(self, bbox: BBox) -> tuple[int | None, bool]:
        line_num, verdict, _ = self.judge(bbox)
        return line_num, verdict == "ok"
