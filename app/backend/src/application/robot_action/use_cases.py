from collections.abc import Callable
from datetime import datetime

from src.application.alert.dto import RaiseAlertInput
from src.application.alert.use_cases import raise_alert
from src.application.robot_action.dto import CreateRobotActionInput, RobotActionDetail, UpdateRobotActionInput
from src.application.retry import retry_on_conflict
from src.application.unit_of_work import UnitOfWork
from src.domain.alert.entities import KIND_FAULT
from src.domain.car.exceptions import CarNotFoundError
from src.domain.robot_action.entities import FAILED, RobotAction
from src.domain.robot_action.exceptions import RobotActionNotFoundError


def _fault_message(a: RobotAction) -> str:
    """대시보드에 보일 실패 요약: '6단계 주유: STOPPED ...' (255자 안)."""
    where = f"{a.step_index}단계 {a.step}" if a.step_index and a.step else "주유"
    return f"{where} 실패: {a.message or '이유 없음'}"[:255]


def _detail(a: RobotAction) -> RobotActionDetail:
    return RobotActionDetail(
        id=a.id,
        car_num=a.car_num,
        line_num=a.line_num,
        fuel_type=a.fuel_type,
        amount=a.amount,
        status=a.status,
        step=a.step,
        step_index=a.step_index,
        step_count=a.step_count,
        message=a.message,
        dispensed_amount=a.dispensed_amount,
        dispensed_liters=a.dispensed_liters,
        created_at=a.created_at,
        started_at=a.started_at,
        finished_at=a.finished_at,
    )


class CreateRobotActionUseCase:
    """중간 노드가 로봇에 주유 goal을 보낼 때 기록을 만든다 (status=requested)."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, data: CreateRobotActionInput) -> RobotActionDetail:
        try:
            if await self._uow.cars.find_by_car_num(data.car_num) is None:
                raise CarNotFoundError(data.car_num)
            action = RobotAction(
                car_num=data.car_num,
                line_num=data.line_num,
                fuel_type=data.fuel_type,
                amount=data.amount,
                created_at=self._clock(),
            )
            await self._uow.robot_actions.add(action)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return _detail(action)


class UpdateRobotActionUseCase:
    """수락·단계 진행(feedback)·결과를 기록한다."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, action_id: int, data: UpdateRobotActionInput) -> RobotActionDetail:
        # 실패 알림이 다른 호출과 동시에 만들어지면(경쟁) 되돌리고 다시 한다
        return await retry_on_conflict(self._uow, lambda: self._update(action_id, data))

    async def _update(self, action_id: int, data: UpdateRobotActionInput) -> RobotActionDetail:
        action = await self._uow.robot_actions.get(action_id)
        if action is None:
            raise RobotActionNotFoundError(action_id)
        now = self._clock()
        was_failed = action.status == FAILED
        action.apply(
            status=data.status,
            now=now,
            step=data.step,
            step_index=data.step_index,
            step_count=data.step_count,
            message=data.message,
            dispensed_amount=data.dispensed_amount,
            dispensed_liters=data.dispensed_liters,
        )
        await self._uow.robot_actions.save(action)
        if action.status == FAILED and not was_failed:
            # 주유 실패: 관리자 호출을 자동으로 (같은 트랜잭션 → 기록과 알림이 함께 남거나 함께 안 남음)
            await raise_alert(self._uow, now, RaiseAlertInput(
                kind=KIND_FAULT,
                line_num=action.line_num,
                car_num=action.car_num,
                message=_fault_message(action),
            ))
        await self._uow.commit()
        return _detail(action)


class ListRobotActionsUseCase:
    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self, limit: int, car_num: str | None = None) -> list[RobotActionDetail]:
        return [_detail(a) for a in await self._uow.robot_actions.list_recent(limit, car_num)]
