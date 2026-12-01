from abc import ABC, abstractmethod

from src.domain.robot_stop.entities import RobotStop


class RobotStopRepository(ABC):
    @abstractmethod
    async def get_or_create_active(self, stop: RobotStop) -> RobotStop: ...

    @abstractmethod
    async def get(self, stop_id: int) -> RobotStop | None: ...

    @abstractmethod
    async def save(self, stop: RobotStop) -> RobotStop: ...

    @abstractmethod
    async def find_active(self) -> RobotStop | None:
        """해제되지 않은 가장 최근 정지 (로봇 1대라 최대 1건)."""

    @abstractmethod
    async def pending_reset_id(self) -> int | None: ...

    @abstractmethod
    async def delete_all(self) -> int:
        """개발용: 모든 정지 기록 삭제."""
