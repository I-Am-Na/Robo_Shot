"""화면 긴급 정지 → 로봇 정지 (polling 연결).

  키오스크 [긴급 정지]  → POST /robot/stop           (RequestStop: 정지 기록 + 관리자 호출(emergency) 함께)
  로봇 server_bridge    → GET  /robot/task 의 stop=true 를 보고 /robo_shot/robot/stop 호출
                        → PUT  /robot/stop/{id}/ack  (AckStop: 로봇 응답 그대로 confirmed | failed)
  키오스크·대시보드      → GET  /robot/stop           ('멈췄습니다'는 confirmed 일 때만)
  대시보드 [정지 해제]   → POST /robot/stop/release   (ReleaseStop)
  로봇 server_bridge    → GET  /robot/task 의 reset_id 를 보고 /robo_shot/robot/reset
                        → PUT  /robot/stop/{id}/reset  (MarkReset: 로봇 reset 확인. 그 전까지 새 주유 없음)
  reset 할 일은 서버에 남으므로 브리지가 재시작돼도 이어서 한다.

정지 중에는 GET /robot/task 가 새 주유를 내주지 않는다 (start=false).
"""

from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel

from src.application.alert.dto import RaiseAlertInput
from src.application.alert.use_cases import raise_alert
from src.application.retry import retry_on_conflict
from src.application.unit_of_work import UnitOfWork
from src.domain.alert.entities import KIND_EMERGENCY
from src.domain.robot_stop.entities import RobotStop
from src.domain.robot_stop.exceptions import RobotStopNotFoundError


class RobotStopDetail(BaseModel):
    id: int
    line_num: int
    car_num: str | None
    status: str
    message: str | None
    requested_at: datetime
    acked_at: datetime | None
    released_at: datetime | None
    reset_at: datetime | None = None


def detail(s: RobotStop) -> RobotStopDetail:
    return RobotStopDetail(
        id=s.id,
        line_num=s.line_num,
        car_num=s.car_num,
        status=s.status,
        message=s.message,
        requested_at=s.requested_at,
        acked_at=s.acked_at,
        released_at=s.released_at,
        reset_at=s.reset_at,
    )


class RequestStopUseCase:
    """키오스크 긴급 정지. 이미 정지 중이면 그 정지를 돌려준다 (연타·두 라인 동시 요청)."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, line_num: int, car_num: str | None) -> RobotStopDetail:
        # 동시에 들어온 다른 요청이 먼저 정지·알림을 만들었으면(DB 고유 제약) 되돌리고 그 기록을 쓴다
        return detail(await retry_on_conflict(self._uow, lambda: self._request(line_num, car_num)))

    async def _request(self, line_num: int, car_num: str | None) -> RobotStop:
        now = self._clock()
        stop = await self._uow.robot_stops.find_active()
        if stop is None:
            stop = RobotStop(line_num=line_num, car_num=car_num, requested_at=now)
            await self._uow.robot_stops.add(stop)  # 경쟁에서 지면 ActiveRobotStopExists
        # 관리자도 바로 알 수 있게 긴급 호출을 같은 트랜잭션에서
        await raise_alert(self._uow, now, RaiseAlertInput(
            kind=KIND_EMERGENCY, line_num=line_num, car_num=car_num, message="화면 긴급 정지 요청",
        ))
        await self._uow.commit()
        return stop


class AckStopUseCase:
    """로봇(server_bridge)이 정지 서비스 응답을 보고한다."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, stop_id: int, stopped: bool, message: str | None) -> RobotStopDetail:
        try:
            # 잠근 최신 행으로: 관리자 해제가 먼저 커밋됐으면 released 를 보고 거절한다 (해제를 되돌리지 않음)
            stop = await self._uow.robot_stops.get(stop_id, for_update=True)
            if stop is None:
                raise RobotStopNotFoundError(stop_id)
            stop.acknowledge(stopped, message, self._clock())
            await self._uow.robot_stops.save(stop)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return detail(stop)


class ReleaseStopUseCase:
    """관리자가 현장을 확인한 뒤 정지 해제 (대시보드). 해제할 정지가 없으면 RobotStopNotFoundError.

    해제 전 정지가 (예전 데이터 등으로) 여러 건이어도 모두 푼다: 하나라도 남으면 로봇이 계속 정지 상태라서.
    돌려주는 것은 가장 최근 정지.
    """

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self) -> RobotStopDetail:
        try:
            candidates = await self._uow.robot_stops.list_active()
            # 하나씩 기본키로 잠가 최신 상태를 다시 읽는다 (그사이 로봇 응답이 저장돼도 덮어쓰지 않게)
            stops = []
            for c in candidates:
                s = await self._uow.robot_stops.get(c.id, for_update=True)
                if s is not None and s.is_active:
                    stops.append(s)
            if not stops:
                raise RobotStopNotFoundError()
            now = self._clock()
            for s in stops:
                s.release(now)
                await self._uow.robot_stops.save(s)
            stop = max(stops, key=lambda s: s.id)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return detail(stop)


class GetActiveStopUseCase:
    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self) -> RobotStopDetail | None:
        stop = await self._uow.robot_stops.find_active()
        return detail(stop) if stop else None


class MarkResetUseCase:
    """로봇(server_bridge)이 해제 후 /robo_shot/robot/reset 을 마쳤다고 보고한다."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, stop_id: int) -> RobotStopDetail:
        try:
            stop = await self._uow.robot_stops.get(stop_id, for_update=True)
            if stop is None:
                raise RobotStopNotFoundError(stop_id)
            stop.mark_reset(self._clock())
            await self._uow.robot_stops.save(stop)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return detail(stop)
