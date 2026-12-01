from abc import ABC, abstractmethod

from src.domain.alert.entities import Alert


class AlertRepository(ABC):
    @abstractmethod
    async def add(self, alert: Alert) -> Alert: ...

    @abstractmethod
    async def get(self, alert_id: int, for_update: bool = False) -> Alert | None:
        """for_update=True: 트랜잭션이 끝날 때까지 그 행을 잠근다 (읽고 고쳐 쓰는 동안 다른 요청이 못 끼어듦)."""

    @abstractmethod
    async def save(self, alert: Alert) -> Alert: ...

    @abstractmethod
    async def find_active_by_line(self, line_num: int) -> Alert | None:
        """그 라인에서 아직 끝나지 않은(open·acknowledged) 가장 최근 알림."""

    @abstractmethod
    async def list(self, active_only: bool, line_num: int | None, limit: int) -> list[Alert]:
        """최근 생성된 순서로."""

    @abstractmethod
    async def delete_all(self) -> int:
        """개발용: 모든 알림 삭제."""
