from dataclasses import dataclass
from typing import Literal

from src.application.unit_of_work import UnitOfWork

ResetScope = Literal["status", "all"]


@dataclass(frozen=True)
class ResetResult:
    scope: ResetScope
    cars: int  # status: 상태를 비운 차량 수 / all: 삭제한 차량 수
    payments: int
    robot_actions: int
    robot_action_logs: int = 0
    alerts: int = 0
    robot_stops: int = 0


class ResetDataUseCase:
    """개발용 테스트 데이터 정리.

    두 경우 모두 관리자 호출(알림)은 지운다.
    status: 차량은 남기고 대기열·주유 상태(status, status_updated_at)와 유종을 비운다.
            진행 중이던 로봇 실행 기록도 함께 지운다 (상태가 사라지면 의미가 없어서).
    all   : 로봇 실행 기록 → 방문기록 → 차량 순서로 전부 삭제 (외래키 순서).
    """

    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self, scope: ResetScope) -> ResetResult:
        try:
            alerts = await self._uow.alerts.delete_all()  # 관리자 호출도 테스트 데이터라 함께 지운다
            robot_stops = await self._uow.robot_stops.delete_all()  # 긴급 정지 기록도 (로봇 reset 은 브리지가)
            robot_action_logs = await self._uow.robot_action_logs.delete_all()  # robot_action FK 때문에 먼저 삭제
            robot_actions = await self._uow.robot_actions.delete_all()
            if scope == "status":
                payments = 0
                cars = await self._uow.cars.clear_all_statuses()
            else:
                payments = await self._uow.payments.delete_all()
                cars = await self._uow.cars.delete_all()
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return ResetResult(
            scope=scope, cars=cars, payments=payments, robot_actions=robot_actions,
            robot_action_logs=robot_action_logs, alerts=alerts, robot_stops=robot_stops,
        )
