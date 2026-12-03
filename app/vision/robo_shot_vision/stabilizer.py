"""프레임마다 나오는 판단을 모아 확정하고, 서버에 보낼지 정한다.

- 같은 번호판의 최근 stable_frames번 판단(window초 이내)이 모두 같은 (라인, is_line)이어야 확정한다.
  → OCR이 한두 번 잘못 읽은 번호는 따로 모여 stable_frames에 못 미치므로 걸러진다.
  → 구역이 바뀌면(진입 → 정지) stable_frames 프레임 뒤에 바로 반영된다.
- 확정된 판단은
  · 처음이면 보낸다
  · 라인/is_line이 바뀌면 보낸다 (진입 구역 → 정지 구역 등)
  · 같은 상태가 계속되면 resend_interval초마다 한 번만 다시 보낸다
  → 매 프레임 PUT /car를 보내지 않는다 (서버 payment 행이 쌓이지 않게).
- forget_after초 동안 안 보인 차량은 잊는다 (다음에 오면 다시 '처음').
  이때 서버에 보낸 적 있는 차량이면 이탈(reason="left")을 한 번 보고한다
  → 주문 전에 떠난 차량이나 OCR 오독으로 생긴 가짜 차량이 대기열을 막지 않게.
  (주유 중 차량은 가려져서 못 보는 것일 수 있어 서버가 무시한다)
"""

from collections import deque
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Observation:
    plate: str
    line_num: int
    is_line: bool
    t: float  # 초 (time.monotonic 등)
    bbox: tuple[float, float, float, float] | None = None  # 판단에 쓴 박스 (멈춤 확인용, 없어도 됨)
    car_bbox: tuple[float, float, float, float] | None = None  # 차 박스 (번호판 박스는 넣지 않음, 광고 사진 자르기용)


@dataclass(frozen=True)
class Report:
    """서버에 보낼 PUT /car 내용."""

    car_num: str
    line_num: int
    is_line: bool
    reason: str  # new | changed | resend | left
    # 확정할 때의 차 박스 [x1, y1, x2, y2] — 광고 분석이 이 차만 잘라 씀. 차 박스가 없으면 None (비교에서는 뺌)
    bbox: tuple[float, float, float, float] | None = field(default=None, compare=False)
    # 정차 확정 순간의 관제 화면 JPEG (pipeline 이 붙임, 비교·출력에서는 뺌)
    snapshot: bytes | None = field(default=None, compare=False, repr=False)


class Stabilizer:
    def __init__(
        self,
        stable_frames: int = 5,
        window: float = 2.0,
        resend_interval: float = 30.0,
        forget_after: float = 15.0,
        min_ratio: float = 1.0,
        still_px: float | None = None,
        min_span: float | None = None,
    ):
        self.stable_frames = stable_frames
        self.window = window
        self.resend_interval = resend_interval
        self.forget_after = forget_after
        self.min_ratio = min_ratio  # 확정에 필요한 같은 판단 비율 (1.0 = 전부 같아야 함)
        self.still_px = still_px    # is_line=True 확정 전, 박스가 이만큼(px) 이하로만 움직였는지 (None = 안 봄)
        # 시간 기준 확정 (None = 예전처럼 최근 stable_frames 장): window 초 안 판정 전부를 보고,
        # 판정이 min_span 초 이상 쌓였을 때만 확정 → 처리 속도(fps)와 상관없이 '2초 동안 75%'
        self.min_span = min_span
        self._history: dict[str, deque[Observation]] = {}
        self._last_seen: dict[str, float] = {}
        self._sent: dict[str, tuple[tuple[int, bool], float]] = {}  # plate -> ((line, is_line), t)
        # 이번에 보낸 보고 직전의 _sent 값 (전송 실패 시 되돌리기용; None = 서버가 아직 모르는 차)
        self._prev: dict[str, tuple[tuple[int, bool], float] | None] = {}

    def update(self, observations: list[Observation], now: float) -> list[Report]:
        for ob in observations:
            self._history.setdefault(ob.plate, deque()).append(ob)
            self._last_seen[ob.plate] = ob.t

        reports: list[Report] = []
        for plate, hist in list(self._history.items()):
            while hist and now - hist[0].t > self.window:
                hist.popleft()
            if len(hist) < self.stable_frames:
                continue
            if self.min_span is not None:
                if hist[-1].t - hist[0].t < self.min_span:
                    continue                           # 아직 min_span 초만큼 보지 못함
                recent = list(hist)
            else:
                recent = list(hist)[-self.stable_frames:]
            counts: dict[tuple[int, bool], int] = {}
            for o in recent:
                counts[(o.line_num, o.is_line)] = counts.get((o.line_num, o.is_line), 0) + 1
            state, n = max(counts.items(), key=lambda kv: kv[1])
            if n < self.min_ratio * len(recent) - 1e-9:
                continue  # 구역 경계에서 왔다 갔다 하는 중
            if self.still_px is not None and not self._still(recent):
                continue  # 아직 움직이는 중 (정상·진입 중 모두, 지나가는 차는 확정하지 않음)

            last = self._sent.get(plate)
            if last is None:
                reason = "new"
            elif last[0] != state:
                reason = "changed"
            elif self.resend_interval > 0 and now - last[1] >= self.resend_interval:   # 0 이면 다시 보내지 않음
                reason = "resend"
            else:
                continue
            self._prev[plate] = last
            self._sent[plate] = (state, now)
            # 사진은 지금 프레임이므로 박스도 지금 프레임의 이 차 관측에서만 (지금 안 보였으면 None → 서버가 화면 전체로 분석)
            bbox = hist[-1].car_bbox if hist[-1].t == now else None
            reports.append(Report(car_num=plate, line_num=state[0], is_line=state[1], reason=reason, bbox=bbox))

        reports += self._forget(now)
        return reports

    def mark_failed(self, plate: str) -> None:
        """전송 실패 → 이번 보고 전 상태로 되돌리고, 이 번호의 판정 이력을 비운다.

        - 이력을 비우므로 다시 보내려면 확정 규칙(min_span·stable_frames)을 처음부터 다시 만족해야 한다
          (서버가 꺼져 있어도 매 프레임 재전송하지 않음).
        - 서버가 이미 아는 차(이전 보고 성공)는 그 상태를 유지하므로, 재시도 전에 차가 사라져도 left 를 보낸다.
        """
        if plate in self._prev:
            prev = self._prev.pop(plate)
            if prev is None:
                self._sent.pop(plate, None)   # 서버가 아직 모르는 차 → 이탈 보고도 필요 없음
            else:
                self._sent[plate] = prev      # 서버가 아는 마지막 상태 → 다음 확정 때 changed 로 다시 보냄
        if plate in self._history:
            self._history[plate].clear()

    def _still(self, recent: list[Observation]) -> bool:
        """앞 절반과 뒤 절반의 박스 위치(가운데 값) 차이가 still_px 이하인지. 아래 변은 가려질 수 있어 x1·y1·x2 만."""
        boxes = [o.bbox for o in recent if o.bbox is not None]
        if len(boxes) < 4:
            return True
        h = len(boxes) // 2

        def med(bs, i):
            v = sorted(b[i] for b in bs)
            return v[len(v) // 2]

        return max(abs(med(boxes[:h], i) - med(boxes[h:], i)) for i in (0, 1, 2)) <= self.still_px

    def _forget(self, now: float) -> list[Report]:
        left: list[Report] = []
        for plate, seen in list(self._last_seen.items()):
            if now - seen > self.forget_after:
                self._last_seen.pop(plate, None)
                self._history.pop(plate, None)
                sent = self._sent.pop(plate, None)
                if sent is not None:
                    (line_num, _), _ = sent
                    left.append(Report(car_num=plate, line_num=line_num, is_line=False, reason="left"))
        return left
