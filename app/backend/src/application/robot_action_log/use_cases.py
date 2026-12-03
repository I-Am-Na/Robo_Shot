from collections.abc import Callable
from datetime import datetime

from src.application.robot_action.dto import RobotActionDetail
from src.application.robot_action.use_cases import to_detail as to_action_detail
from src.application.robot_action_log.dto import CreateRobotActionLogInput, RobotActionLogDetail
from src.application.unit_of_work import UnitOfWork
from src.domain.robot_action.exceptions import RobotActionNotFoundError
from src.domain.robot_action_log.entities import STEP_NAMES, STEP_SEQ, RobotActionLog


def to_detail(log: RobotActionLog) -> RobotActionLogDetail:
    return RobotActionLogDetail(
        id=log.id,
        robot_action_id=log.robot_action_id,
        step_index=log.step_index,
        step_seq=log.step_seq,
        step_name=log.step_name,
        status=log.status,
        message=log.message,
        completed_at=log.completed_at,
    )


class CreateRobotActionLogUseCase:
    """로봇이 단계를 끝낼 때 호출. step_index가 로그 대상(9단계)이 아니면(DISPENSE=6, HOME=11 등)
    에러 없이 None을 돌려준다(조용히 무시)."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, action_id: int, data: CreateRobotActionLogInput) -> RobotActionLogDetail | None:
        try:
            action = await self._uow.robot_actions.get(action_id)
            if action is None:
                raise RobotActionNotFoundError(action_id)
            if data.step_index not in STEP_NAMES:
                return None
            log = RobotActionLog(
                robot_action_id=action_id,
                step_index=data.step_index,
                step_seq=STEP_SEQ[data.step_index],
                step_name=STEP_NAMES[data.step_index],
                status=data.status,
                message=data.message,
                completed_at=self._clock(),
            )
            await self._uow.robot_action_logs.add(log)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return to_detail(log)


class ListRobotActionLogsUseCase:
    """상세 페이지용: 주유 건 요약 + 로그 목록을 함께 돌려준다."""

    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self, action_id: int) -> tuple[RobotActionDetail, list[RobotActionLogDetail]]:
        action = await self._uow.robot_actions.get(action_id)
        if action is None:
            raise RobotActionNotFoundError(action_id)
        logs = await self._uow.robot_action_logs.list_by_action(action_id)
        return to_action_detail(action), [to_detail(log) for log in logs]
