"""관리자 호출 (알림).

- 키오스크 [도움 요청]·[관리자 호출] → RaiseAlertUseCase
- 로봇 주유 실패 → UpdateRobotActionUseCase 가 raise_alert() 로 fault 알림을 같은 트랜잭션에서 만든다
- 대시보드 [확인]·[해결] → Acknowledge / Resolve
- 관리자가 로봇 문제를 처리하면(정지 해제·차량 완료) 로봇 관련 알림은 resolve_robot_alerts() 로 함께 닫는다.
  손님 [도움 요청]만 있는 알림은 자동으로 닫지 않는다 (사람이 직접 확인해야 함).
라인마다 진행 중 알림은 1건: 또 부르면 새로 만들지 않고 그 알림을 갱신한다 (Alert.merge).
"""

from collections.abc import Callable
from datetime import datetime

from src.application.alert.dto import AlertDetail, RaiseAlertInput
from src.application.unit_of_work import UnitOfWork
from src.domain.alert.entities import KIND_HELP, Alert
from src.domain.alert.exceptions import AlertNotFoundError


def detail(a: Alert) -> AlertDetail:
    return AlertDetail(
        id=a.id,
        kind=a.kind,
        line_num=a.line_num,
        car_num=a.car_num,
        message=a.message,
        status=a.status,
        created_at=a.created_at,
        acknowledged_at=a.acknowledged_at,
        resolved_at=a.resolved_at,
    )


async def raise_alert(uow: UnitOfWork, now: datetime, data: RaiseAlertInput) -> Alert:
    """알림 만들기 (커밋은 부른 쪽이). 같은 라인에 진행 중 알림이 있으면 그것을 갱신해 돌려준다."""
    alert = Alert(
        kind=data.kind,
        line_num=data.line_num,
        car_num=data.car_num,
        message=data.message,
        created_at=now,
    )
    current = await uow.alerts.get_or_create_active(alert)
    if current.merge(data.kind, data.car_num, data.message):
        await uow.alerts.save(current)
    return current


async def resolve_robot_alerts(
    uow: UnitOfWork, now: datetime, line_num: int | None = None, car_num: str | None = None
) -> int:
    """진행 중인 로봇 관련 알림(긴급 정지·주유 실패)을 닫는다 (커밋은 부른 쪽이). 닫은 수를 돌려준다.

    line_num 을 주면 그 라인만, car_num 을 주면 그 차량(또는 차량 없는) 알림만.
    """
    closed = 0
    for alert in await uow.alerts.list(True, line_num, 50):
        if alert.kind == KIND_HELP:
            continue
        if car_num is not None and alert.car_num not in (None, car_num):
            continue
        alert.resolve(now)
        await uow.alerts.save(alert)
        closed += 1
    return closed


class RaiseAlertUseCase:
    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, data: RaiseAlertInput) -> AlertDetail:
        try:
            alert = await raise_alert(self._uow, self._clock(), data)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return detail(alert)


class _ChangeAlert:
    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    def _apply(self, alert: Alert, now: datetime) -> None:
        raise NotImplementedError

    async def execute(self, alert_id: int) -> AlertDetail:
        try:
            alert = await self._uow.alerts.get(alert_id)
            if alert is None:
                raise AlertNotFoundError(alert_id)
            self._apply(alert, self._clock())
            await self._uow.alerts.save(alert)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise
        return detail(alert)


class AcknowledgeAlertUseCase(_ChangeAlert):
    """관리자가 확인함 → 키오스크에 '관리자가 확인했습니다'."""

    def _apply(self, alert: Alert, now: datetime) -> None:
        alert.acknowledge(now)


class ResolveAlertUseCase(_ChangeAlert):
    """처리 끝 → 키오스크 안내가 사라진다."""

    def _apply(self, alert: Alert, now: datetime) -> None:
        alert.resolve(now)


class ListAlertsUseCase:
    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self, active_only: bool, line_num: int | None, limit: int) -> list[AlertDetail]:
        return [detail(a) for a in await self._uow.alerts.list(active_only, line_num, limit)]
