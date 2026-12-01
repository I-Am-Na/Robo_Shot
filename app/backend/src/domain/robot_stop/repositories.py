from abc import ABC, abstractmethod

from src.domain.robot_stop.entities import RobotStop


class RobotStopRepository(ABC):
    @abstractmethod
    async def add(self, stop: RobotStop) -> RobotStop:
        """해제 전 정지가 이미 있으면 ActiveRobotStopExists (저장소가 원자적으로 막는다)."""

    @abstractmethod
    async def get(self, stop_id: int, for_update: bool = False) -> RobotStop | None:
        """for_update=True: 트랜잭션이 끝날 때까지 그 행을 잠근다 (읽고 고쳐 쓰는 동안 다른 요청이 못 끼어듦)."""

    @abstractmethod
    async def save(self, stop: RobotStop) -> RobotStop: ...

    @abstractmethod
    async def find_active(self) -> RobotStop | None:
        """해제되지 않은 가장 최근 정지 (로봇 1대라 최대 1건)."""

    @abstractmethod
    async def find_reset_pending(self) -> RobotStop | None:
        """해제됐지만 로봇 reset 확인이 안 된 가장 최근 정지 (브리지가 재시작돼도 reset 을 이어서 하게)."""

    @abstractmethod
    async def list_active(self) -> list[RobotStop]:
        """해제되지 않은 정지 전부 (정상이면 0~1건. 해제할 때 남김없이 풀기 위해)."""

    @abstractmethod
    async def delete_all(self) -> int:
        """개발용: 모든 정지 기록 삭제."""
