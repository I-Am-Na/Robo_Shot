from abc import ABC, abstractmethod
from datetime import datetime

from src.domain.robot_action.entities import RobotAction


class RobotActionRepository(ABC):
    @abstractmethod
    async def add(self, action: RobotAction) -> RobotAction: ...

    @abstractmethod
    async def get(self, action_id: int) -> RobotAction | None: ...

    @abstractmethod
    async def save(self, action: RobotAction) -> RobotAction: ...

    @abstractmethod
    async def list_recent(self, limit: int, car_num: str | None = None) -> list[RobotAction]:
        """최근 생성된 순서로."""

    @abstractmethod
    async def list_created_between(self, start: datetime, end: datetime) -> list[RobotAction]:
        """start 이상 end 미만에 만들어진 기록 (오늘 현황 집계용)."""

    @abstractmethod
    async def delete_all(self) -> int:
        """개발용: 모든 실행 기록 삭제."""
