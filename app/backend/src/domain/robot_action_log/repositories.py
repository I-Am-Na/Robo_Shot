from abc import ABC, abstractmethod

from src.domain.robot_action_log.entities import RobotActionLog


class RobotActionLogRepository(ABC):
    @abstractmethod
    async def add(self, log: RobotActionLog) -> RobotActionLog: ...

    @abstractmethod
    async def list_by_action(self, robot_action_id: int) -> list[RobotActionLog]:
        """단계 순서(step_seq) 오름차순."""

    @abstractmethod
    async def delete_all(self) -> int:
        """개발용: 모든 로그 삭제."""
