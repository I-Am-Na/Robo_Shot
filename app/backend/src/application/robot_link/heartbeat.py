"""로봇 연결 상태: 로봇 PC의 server_bridge 가 GET /robot/task 를 0.5초마다 부르는 것을 '살아 있음' 신호로 쓴다.

서버 프로세스 메모리에만 기억한다 (DB 저장 X). 서버를 다시 켜면 다음 폴링(0.5초) 전까지 '기록 없음'.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RobotLinkStatus:
    connected: bool
    last_seen_at: datetime | None  # 마지막으로 로봇이 서버를 부른 시각
    seconds_since: float | None  # 그로부터 지난 초. 기록이 없으면 None
    timeout_s: float  # 이 시간보다 오래 소식이 없으면 끊김


class RobotHeartbeat:
    def __init__(self, clock: Callable[[], datetime], timeout_s: float = 3.0):
        self._clock = clock
        self._timeout_s = timeout_s
        self._last: datetime | None = None

    def beat(self) -> None:
        self._last = self._clock()

    def status(self) -> RobotLinkStatus:
        if self._last is None:
            return RobotLinkStatus(False, None, None, self._timeout_s)
        since = max(0.0, (self._clock() - self._last).total_seconds())
        return RobotLinkStatus(since <= self._timeout_s, self._last, round(since, 1), self._timeout_s)
