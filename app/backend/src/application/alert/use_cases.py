"""관리자 호출 (알림).

- 키오스크 [도움 요청]·[관리자 호출] → RaiseAlertUseCase
- 로봇 주유 실패 → UpdateRobotActionUseCase 가 raise_alert() 로 fault 알림을 같은 트랜잭션에서 만든다
- 대시보드 [확인]·[해결] → Acknowledge / Resolve
라인마다 진행 중 알림은 1건: 또 부르면 새로 만들지 않고 그 알림을 갱신한다 (Alert.merge).
"""

from collections.abc import Callable
from datetime import datetime

from src.application.alert.dto import AlertDetail, RaiseAlertInput
from src.application.retry import retry_on_conflict
from src.application.unit_of_work import UnitOfWork
from src.domain.alert.entities import Alert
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
    """알림 만들기 (커밋은 부른 쪽이). 같은 라인에 진행 중 알림이 있으면 그것을 갱신해 돌려준다.

    동시에 두 요청이 '없음'을 읽으면 늦은 쪽 add 가 ActiveAlertExists 를 낸다 → 부른 쪽이 retry_on_conflict 로 다시.
    """
    found = await uow.alerts.find_active_by_line(data.line_num)
    # 있으면 기본키로 잠가 최신 상태를 다시 읽는다: 그사이 해결(resolved)됐으면 되살리지 않고 새로 만든다
    current = await uow.alerts.get(found.id, for_update=True) if found is not None else None
    if current is not None and current.is_active:
        if current.merge(data.kind, data.car_num, data.message):
            await uow.alerts.save(current)
        return current
    alert = Alert(
        kind=data.kind,
        line_num=data.line_num,
        car_num=data.car_num,
        message=data.message,
        created_at=now,
    )
    await uow.alerts.add(alert)
    return alert


class RaiseAlertUseCase:
    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    async def execute(self, data: RaiseAlertInput) -> AlertDetail:
        async def work() -> Alert:
            alert = await raise_alert(self._uow, self._clock(), data)
            await self._uow.commit()
            return alert

        return detail(await retry_on_conflict(self._uow, work))


class _ChangeAlert:
    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime]):
        self._uow = uow
        self._clock = clock

    def _apply(self, alert: Alert, now: datetime) -> None:
        raise NotImplementedError

    async def execute(self, alert_id: int) -> AlertDetail:
        try:
            # 잠근 최신 행으로: 동시에 온 확인·해결이 서로의 결과를 덮어쓰지 않게
            alert = await self._uow.alerts.get(alert_id, for_update=True)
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
