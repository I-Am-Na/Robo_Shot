"""동시 요청 경쟁 처리: DB 고유 제약에 걸리면(다른 요청이 먼저 만듦) 되돌리고 한 번 더 한다.

다시 할 때는 먼저 만든 기록을 읽게 되므로 중복 대신 그 기록을 갱신한다
(해제 전 긴급 정지는 1건, 라인마다 진행 중 관리자 호출은 1건).
"""

from collections.abc import Awaitable, Callable
from typing import TypeVar

from src.application.unit_of_work import UnitOfWork
from src.domain.alert.exceptions import ActiveAlertExists
from src.domain.robot_stop.exceptions import ActiveRobotStopExists

T = TypeVar("T")

CONFLICTS = (ActiveAlertExists, ActiveRobotStopExists)


async def retry_on_conflict(uow: UnitOfWork, work: Callable[[], Awaitable[T]], attempts: int = 3) -> T:
    """work 는 한 트랜잭션(마지막에 commit). 실패하면 rollback, 경쟁 충돌이면 다시 시도."""
    for attempt in range(1, attempts + 1):
        try:
            return await work()
        except CONFLICTS:
            await uow.rollback()
            if attempt == attempts:
                raise
        except Exception:
            await uow.rollback()
            raise
    raise AssertionError("unreachable")
