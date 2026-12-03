"""화면 긴급 정지: 요청 → 로봇 polling 에 stop → 로봇 응답(확인·실패) → 관리자 해제."""

import pytest

from src.application.dev.use_cases import ResetDataUseCase
from src.application.robot_stop.use_cases import (
    AckStopUseCase,
    GetActiveStopUseCase,
    ReleaseStopUseCase,
    ReportResetUseCase,
    RequestStopUseCase,
)
from src.domain.car.value_objects import FuelType
from src.domain.robot_stop.exceptions import RobotStopAlreadyReleased, RobotStopNotFoundError
from tests.test_visit_car_use_case import Station, _pay_uc, _robot_uc


def _ucs(s: Station):
    return (
        RequestStopUseCase(s.uow, s.clock),
        AckStopUseCase(s.uow, s.clock),
        ReleaseStopUseCase(s.uow, s.clock),
        GetActiveStopUseCase(s.uow),
    )


async def _fueling_station() -> Station:
    s = Station()
    await s.visit("11가1111")
    await _pay_uc(s).execute("11가1111", FuelType.GASOLINE, 50000)
    return s


@pytest.mark.asyncio
async def test_stop_is_handed_to_robot_instead_of_fueling_task():
    s = await _fueling_station()
    request, *_ = _ucs(s)
    assert (await _robot_uc(s).execute()).start is True

    stop = await request.execute(1, "11가1111")
    assert (stop.status, stop.line_num, stop.car_num) == ("requested", 1, "11가1111")

    task = await _robot_uc(s).execute()
    assert (task.start, task.stop, task.stop_id) == (False, True, stop.id)  # 정지 중엔 새 주유 없음


@pytest.mark.asyncio
async def test_stop_also_raises_emergency_alert():
    s = await _fueling_station()
    request, *_ = _ucs(s)
    await request.execute(1, "11가1111")
    alerts = list(s.uow.alerts.items.values())
    assert len(alerts) == 1
    assert (alerts[0].kind, alerts[0].status, alerts[0].message) == ("emergency", "open", "화면 긴급 정지 요청")


@pytest.mark.asyncio
async def test_repeated_requests_reuse_the_active_stop():
    s = await _fueling_station()
    request, *_ = _ucs(s)
    a = await request.execute(1, "11가1111")
    b = await request.execute(2, None)  # 다른 라인에서 또 눌러도 로봇은 1대
    assert a.id == b.id
    assert len(s.uow.robot_stops.items) == 1


@pytest.mark.asyncio
async def test_robot_confirms_then_admin_releases_and_fueling_task_returns():
    s = await _fueling_station()
    request, ack, release, get_active = _ucs(s)
    stop = await request.execute(1, "11가1111")

    s.clock.tick(1)
    acked = await ack.execute(stop.id, True, "로봇 move_stop 응답 확인")
    assert acked.status == "confirmed" and acked.acked_at is not None

    released = await release.execute(stop.id)
    assert released.status == "released" and released.released_at is not None
    assert await get_active.execute() is None
    task = await _robot_uc(s).execute()
    assert task.reset_id == stop.id and not task.start
    report = ReportResetUseCase(s.uow)
    await report.execute(stop.id, False)
    assert (await _robot_uc(s).execute()).reset_id == stop.id
    await report.execute(stop.id, True)
    task = await _robot_uc(s).execute()
    assert task.stop is False and task.start is True  # 해제 후에는 다시 평소 polling


@pytest.mark.asyncio
async def test_failed_stop_is_reported_and_later_success_confirms():
    s = await _fueling_station()
    request, ack, *_ = _ucs(s)
    stop = await request.execute(1, None)
    failed = await ack.execute(stop.id, False, "정지 서비스가 없습니다")
    assert failed.status == "failed" and failed.message == "정지 서비스가 없습니다"

    ok = await ack.execute(stop.id, True, "재시도 성공")
    assert ok.status == "confirmed"

    # 한 번 멈춤이 확인되면 이후 실패 응답으로 되돌리지 않는다
    still = await ack.execute(stop.id, False, "재시도 중 오류")
    assert still.status == "confirmed"


@pytest.mark.asyncio
async def test_errors_unknown_stop_release_without_stop_and_ack_after_release():
    s = await _fueling_station()
    request, ack, release, _ = _ucs(s)
    with pytest.raises(RobotStopNotFoundError):
        await release.execute(999)
    with pytest.raises(RobotStopNotFoundError):
        await ack.execute(999, True, None)
    stop = await request.execute(1, None)
    await release.execute(stop.id)
    with pytest.raises(RobotStopAlreadyReleased):
        await ack.execute(stop.id, True, None)


@pytest.mark.asyncio
async def test_new_stop_after_release_is_a_new_record():
    s = await _fueling_station()
    request, _, release, _ = _ucs(s)
    a = await request.execute(1, None)
    await release.execute(a.id)
    b = await request.execute(1, None)
    with pytest.raises(RobotStopNotFoundError):
        await release.execute(a.id)
    assert (await s.uow.robot_stops.find_active()).id == b.id
    assert b.id != a.id and b.status == "requested"


@pytest.mark.asyncio
async def test_dev_reset_clears_stops():
    s = await _fueling_station()
    request, *_ = _ucs(s)
    await request.execute(1, None)
    result = await ResetDataUseCase(s.uow).execute("status")
    assert result.robot_stops == 1 and s.uow.robot_stops.items == {}


# --- 처리하면 알림도 닫힌다 (키오스크 '관리자에게 알렸습니다'가 남던 문제) ---

from src.application.alert.dto import RaiseAlertInput  # noqa: E402
from src.application.alert.use_cases import raise_alert  # noqa: E402
from src.domain.alert.entities import KIND_FAULT, KIND_HELP  # noqa: E402


def _active_alerts(s: Station):
    return [a for a in s.uow.alerts.items.values() if a.is_active]


@pytest.mark.asyncio
async def test_release_resolves_emergency_and_fault_alerts_but_keeps_help():
    s = await _fueling_station()
    request, ack, release, _ = _ucs(s)
    stop = await request.execute(1, "11가1111")  # 1번 라인 emergency 알림
    await raise_alert(s.uow, s.clock(), RaiseAlertInput(kind=KIND_FAULT, line_num=2, car_num="22가2222", message="실패"))
    await ack.execute(stop.id, True, "ok")

    await release.execute(stop.id)
    assert _active_alerts(s) == []  # 긴급·실패 알림 모두 닫힘


@pytest.mark.asyncio
async def test_release_keeps_customer_help_request():
    s = await _fueling_station()
    request, ack, release, _ = _ucs(s)
    stop = await request.execute(1, "11가1111")
    await raise_alert(s.uow, s.clock(), RaiseAlertInput(kind=KIND_HELP, line_num=2, car_num=None, message="도움"))
    await release.execute(stop.id)
    active = _active_alerts(s)
    assert [(a.kind, a.line_num) for a in active] == [("help", 2)]  # 손님 도움 요청은 사람이 직접 닫는다


@pytest.mark.asyncio
async def test_completing_car_resolves_its_fault_alert_only():
    s = await _fueling_station()  # 11가1111 paid, 1번 라인
    await raise_alert(s.uow, s.clock(), RaiseAlertInput(kind=KIND_FAULT, line_num=1, car_num="11가1111", message="실패"))
    await raise_alert(s.uow, s.clock(), RaiseAlertInput(kind=KIND_FAULT, line_num=2, car_num="99하9999", message="다른 차"))

    await s.complete_uc.execute("11가1111")  # 관리자가 실패 차량을 완료 처리
    assert [(a.line_num, a.car_num) for a in _active_alerts(s)] == [(2, "99하9999")]
