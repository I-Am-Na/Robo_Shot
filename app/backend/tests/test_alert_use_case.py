"""관리자 호출: 만들기·중복 방지·확인·해결, 로봇 실패 시 자동 알림, 개발용 초기화."""

from datetime import timedelta

import pytest

from src.application.alert.dto import RaiseAlertInput
from src.application.alert.use_cases import (
    AcknowledgeAlertUseCase,
    ListAlertsUseCase,
    RaiseAlertUseCase,
    ResolveAlertUseCase,
)
from src.application.dev.use_cases import ResetDataUseCase
from src.domain.alert.entities import Alert
from src.domain.alert.exceptions import AlertNotFoundError, InvalidAlertTransition
from tests.test_robot_action_use_case import T0, goal, setup, upd
from tests.test_visit_car_use_case import Clock, FakeUnitOfWork


def _ucs(uow=None, clock=None):
    uow = uow or FakeUnitOfWork()
    clock = clock or Clock(T0)
    return (
        uow,
        clock,
        RaiseAlertUseCase(uow, clock),
        AcknowledgeAlertUseCase(uow, clock),
        ResolveAlertUseCase(uow, clock),
        ListAlertsUseCase(uow),
    )


@pytest.mark.asyncio
async def test_help_then_ack_then_resolve():
    uow, clock, raise_uc, ack_uc, resolve_uc, list_uc = _ucs()
    a = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1, car_num="11가1111"))
    assert (a.kind, a.status, a.line_num, a.car_num) == ("help", "open", 1, "11가1111")
    assert uow.committed

    clock.now = T0 + timedelta(minutes=1)
    a = await ack_uc.execute(a.id)
    assert a.status == "acknowledged" and a.acknowledged_at == T0 + timedelta(minutes=1)
    assert [x.id for x in await list_uc.execute(True, 1, 20)] == [a.id]  # 확인돼도 아직 진행 중

    clock.now = T0 + timedelta(minutes=5)
    a = await resolve_uc.execute(a.id)
    assert a.status == "resolved" and a.resolved_at == T0 + timedelta(minutes=5)
    assert await list_uc.execute(True, None, 20) == []  # 처리 끝 → 진행 중 목록에서 빠짐
    assert len(await list_uc.execute(False, None, 20)) == 1  # 기록은 남음


@pytest.mark.asyncio
async def test_repeated_calls_on_same_line_reuse_one_alert_and_escalate():
    uow, _, raise_uc, ack_uc, _, list_uc = _ucs()
    first = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))
    again = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))  # 버튼 연타
    assert again.id == first.id
    await ack_uc.execute(first.id)

    # 긴급 정지 화면에서 다시 부르면 더 급한 종류로 올리고, 관리자가 다시 보도록 '안 읽음'으로
    up = await raise_uc.execute(RaiseAlertInput(kind="emergency", line_num=1, car_num="11가1111"))
    assert up.id == first.id
    assert (up.kind, up.status, up.acknowledged_at, up.car_num) == ("emergency", "open", None, "11가1111")

    # 덜 급한 호출은 종류를 내리지 않는다
    down = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))
    assert down.kind == "emergency"

    # 다른 라인은 따로
    other = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=2))
    assert other.id != first.id
    assert len(await list_uc.execute(True, None, 20)) == 2


@pytest.mark.asyncio
async def test_new_alert_after_resolved():
    _, _, raise_uc, _, resolve_uc, _ = _ucs()
    a = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))
    await resolve_uc.execute(a.id)
    b = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))
    assert b.id != a.id and b.status == "open"


@pytest.mark.asyncio
async def test_invalid_transitions_and_unknown_id():
    _, _, raise_uc, ack_uc, resolve_uc, _ = _ucs()
    a = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))
    await ack_uc.execute(a.id)
    with pytest.raises(InvalidAlertTransition):
        await ack_uc.execute(a.id)  # 두 번 확인
    await resolve_uc.execute(a.id)
    with pytest.raises(InvalidAlertTransition):
        await resolve_uc.execute(a.id)  # 끝난 알림
    with pytest.raises(AlertNotFoundError):
        await ack_uc.execute(999)


@pytest.mark.asyncio
async def test_robot_failure_raises_fault_alert_once():
    uow, clock, create, update = setup()
    action = await create.execute(goal())
    await update.execute(action.id, upd("running", step="주유", step_index=6, step_count=11))
    assert uow.alerts.items == {}  # 진행 중에는 알림 없음

    await update.execute(action.id, upd("failed", message="STOPPED: 주유 중 정지"))
    alerts = list(uow.alerts.items.values())
    assert len(alerts) == 1
    fault = alerts[0]
    assert (fault.kind, fault.status, fault.line_num, fault.car_num) == ("fault", "open", 1, "11가1111")
    assert fault.message == "6단계 주유 실패: STOPPED: 주유 중 정지"


@pytest.mark.asyncio
async def test_success_and_cancel_do_not_raise_alerts():
    uow, _, create, update = setup()
    a = await create.execute(goal())
    await update.execute(a.id, upd("running"))
    await update.execute(a.id, upd("succeeded"))
    b = await create.execute(goal("22나2222"))
    await update.execute(b.id, upd("canceled"))
    assert uow.alerts.items == {}


@pytest.mark.asyncio
async def test_fault_on_line_with_help_open_escalates_existing():
    uow, clock, create, update = setup()
    raise_uc = RaiseAlertUseCase(uow, clock)
    help_alert = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))
    action = await create.execute(goal())
    await update.execute(action.id, upd("failed", message="MOTION_FAILED"))
    assert len(uow.alerts.items) == 1
    merged = uow.alerts.items[help_alert.id]
    assert merged.kind == "fault" and merged.message == "주유 실패: MOTION_FAILED"


@pytest.mark.asyncio
async def test_dev_reset_clears_alerts():
    uow, _, raise_uc, *_ = _ucs()
    await raise_uc.execute(RaiseAlertInput(kind="help", line_num=1))
    result = await ResetDataUseCase(uow).execute("status")
    assert result.alerts == 1 and uow.alerts.items == {}


@pytest.mark.asyncio
async def test_concurrent_call_that_loses_the_race_merges_into_existing_alert():
    """두 요청이 동시에 '진행 중 없음'을 읽어도 라인마다 1건 (저장소 고유 제약) → 진 쪽은 그 알림을 갱신해 돌려받는다."""
    uow, _, raise_uc, *_ = _ucs()
    first = await raise_uc.execute(RaiseAlertInput(kind="help", line_num=2))

    repo = uow.alerts
    real_find = repo.find_active_by_line
    calls = {"n": 0}

    async def stale_find_once(line_num):
        calls["n"] += 1
        return None if calls["n"] == 1 else await real_find(line_num)

    repo.find_active_by_line = stale_find_once
    second = await raise_uc.execute(RaiseAlertInput(kind="emergency", line_num=2, car_num="22나2222"))

    assert second.id == first.id
    assert second.kind == "emergency"  # 다시 할 때 격상
    assert len([a for a in repo.items.values() if a.line_num == 2]) == 1
    assert uow.rolled_back


@pytest.mark.asyncio
async def test_robot_failure_alert_race_retries_whole_update():
    """실패 알림이 동시에 만들어져 충돌해도 로봇 기록 갱신이 되돌려졌다가 다시 성공한다."""
    uow, clock, create, update = setup()
    action = await create.execute(goal())
    repo = uow.alerts
    real_find = repo.find_active_by_line
    calls = {"n": 0}

    async def stale_find_once(line_num):
        calls["n"] += 1
        if calls["n"] == 1:
            # 경쟁: 다른 세션이 같은 라인에 먼저 알림을 만들어 커밋한 상황
            repo.items[99] = Alert(kind="help", line_num=1, created_at=T0, id=99)
            return None
        return await real_find(line_num)

    repo.find_active_by_line = stale_find_once
    result = await update.execute(action.id, upd("failed", message="MOTION_FAILED"))
    assert result.status == "failed"
    alerts = [a for a in repo.items.values() if a.line_num == 1]
    assert len(alerts) == 1 and alerts[0].kind == "fault"
