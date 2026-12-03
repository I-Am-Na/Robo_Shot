"""화면 긴급 정지 → 로봇 정지 (polling 연결).

  키오스크 [긴급 정지]  → POST /robot/stop           (RequestStop: 정지 기록 + 관리자 호출(emergency) 함께)
  로봇 server_bridge    → GET  /robot/task 의 stop=true 를 보고 /robo_shot/robot/stop 호출
                        → PUT  /robot/stop/{id}/ack  (AckStop: 로봇 응답 그대로 confirmed | failed)
  키오스크·대시보드      → GET  /robot/stop           ('멈췄습니다'는 confirmed 일 때만)
  대시보드 [정지 해제]   → POST /robot/stop/release   (ReleaseStop) → 브리지가 stop=false 를 보고 /robo_shot/robot/reset

정지 중에는 GET /robot/task 가 새 주유를 내주지 않는다 (start=false).
"""

from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel

from src.application.alert.dto import RaiseAlertInput
from src.application.alert.use_cases import raise_alert, resolve_robot_alerts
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
    )


class RequestStopUseCase:
    """키오스크 긴급 정지. 이미 정지 중이면 그 정지를 돌려준다 (연타·두 라인 동시 요청)."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, line_num: int, car_num: str | None) -> RobotStopDetail:
        try:
            now = self._clock()
            stop = await self._uow.robot_stops.get_or_create_active(RobotStop(line_num=line_num, car_num=car_num, requested_at=now))
            # 관리자도 바로 알 수 있게 긴급 호출을 같은 트랜잭션에서
            await raise_alert(self._uow, now, RaiseAlertInput(
                kind=KIND_EMERGENCY, line_num=line_num, car_num=car_num, message="화면 긴급 정지 요청",
            ))
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return detail(stop)


class AckStopUseCase:
    """로봇(server_bridge)이 정지 서비스 응답을 보고한다."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, stop_id: int, stopped: bool, message: str | None) -> RobotStopDetail:
        try:
            stop = await self._uow.robot_stops.get(stop_id)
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
    """관리자가 현장을 확인한 뒤 정지 해제 (대시보드). 해제할 정지가 없으면 RobotStopNotFoundError."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, stop_id: int) -> RobotStopDetail:
        try:
            stop = await self._uow.robot_stops.find_active()
            if stop is None:
                raise RobotStopNotFoundError()
            if stop.id != stop_id:
                raise RobotStopNotFoundError(stop_id)
            stop = await self._uow.robot_stops.get(stop_id)
            if stop is None or not stop.is_active:
                raise RobotStopNotFoundError(stop_id)
            now = self._clock()
            stop.release(now)
            await self._uow.robot_stops.save(stop)
            # 관리자가 현장을 확인하고 해제함 → 긴급 정지·주유 실패 알림도 함께 닫는다 (키오스크 '관리자에게 알렸습니다' 해제)
            await resolve_robot_alerts(self._uow, now)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return detail(stop)


class ReportResetUseCase:
    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self, stop_id: int, success: bool) -> RobotStopDetail:
        try:
            stop = await self._uow.robot_stops.get(stop_id)
            if stop is None or stop.is_active:
                raise RobotStopNotFoundError(stop_id)
            if success:
                stop.reset_pending = False
                await self._uow.robot_stops.save(stop)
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
