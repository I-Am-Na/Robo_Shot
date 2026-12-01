from abc import ABC, abstractmethod

from src.domain.alert.entities import Alert


class AlertRepository(ABC):
    @abstractmethod
    async def get_or_create_active(self, alert: Alert) -> Alert: ...

    @abstractmethod
    async def get(self, alert_id: int) -> Alert | None: ...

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
