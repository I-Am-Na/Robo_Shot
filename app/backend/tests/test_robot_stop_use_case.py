"""화면 긴급 정지: 요청 → 로봇 polling 에 stop → 로봇 응답(확인·실패) → 관리자 해제."""

import pytest

from src.application.dev.use_cases import ResetDataUseCase
from src.application.robot_stop.use_cases import (
    AckStopUseCase,
    GetActiveStopUseCase,
    MarkResetUseCase,
    ReleaseStopUseCase,
    RequestStopUseCase,
)
from src.domain.car.value_objects import FuelType
from src.domain.robot_stop.exceptions import RobotStopAlreadyReleased, RobotStopNotFoundError, RobotStopNotReleased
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

    released = await release.execute()
    assert released.status == "released" and released.released_at is not None
    assert await get_active.execute() is None
    task = await _robot_uc(s).execute()
    # 해제 직후: 로봇이 reset 을 마칠 때까지는 reset 만 시키고 주유는 내주지 않는다
    assert (task.stop, task.reset_id, task.start) == (False, stop.id, False)

    reset = await MarkResetUseCase(s.uow, s.clock).execute(stop.id)
    assert reset.reset_at is not None
    task = await _robot_uc(s).execute()
    assert (task.reset_id, task.start, task.car_num) == (None, True, "11가1111")  # 이제 다시 평소 polling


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
        await release.execute()
    with pytest.raises(RobotStopNotFoundError):
        await ack.execute(999, True, None)
    stop = await request.execute(1, None)
    await release.execute()
    with pytest.raises(RobotStopAlreadyReleased):
        await ack.execute(stop.id, True, None)


@pytest.mark.asyncio
async def test_new_stop_after_release_is_a_new_record():
    s = await _fueling_station()
    request, _, release, _ = _ucs(s)
    a = await request.execute(1, None)
    await release.execute()
    b = await request.execute(1, None)
    assert b.id != a.id and b.status == "requested"


@pytest.mark.asyncio
async def test_dev_reset_clears_stops():
    s = await _fueling_station()
    request, *_ = _ucs(s)
    await request.execute(1, None)
    result = await ResetDataUseCase(s.uow).execute("status")
    assert result.robot_stops == 1 and s.uow.robot_stops.items == {}


@pytest.mark.asyncio
async def test_concurrent_request_that_loses_the_race_returns_the_existing_stop():
    """두 요청이 동시에 '정지 없음'을 읽어도 해제 전 정지는 1건 (저장소 고유 제약) → 진 쪽은 그 정지를 돌려받는다."""
    s = await _fueling_station()
    request, *_ = _ucs(s)
    winner = await request.execute(1, "11가1111")

    repo = s.uow.robot_stops
    real_find = repo.find_active
    calls = {"n": 0}

    async def stale_find_once():
        calls["n"] += 1
        return None if calls["n"] == 1 else await real_find()  # 첫 조회는 경쟁 직전의 낡은 값

    repo.find_active = stale_find_once
    loser = await request.execute(2, None)

    assert loser.id == winner.id
    assert len(repo.items) == 1
    assert s.uow.rolled_back  # 실패한 시도는 되돌림


@pytest.mark.asyncio
async def test_release_clears_every_active_stop():
    """예전 데이터 등으로 해제 전 정지가 여러 건이어도 해제 한 번에 모두 풀려 로봇 정지가 남지 않는다."""
    from datetime import datetime

    from src.domain.robot_stop.entities import RobotStop

    s = await _fueling_station()
    _, _, release, get_active = _ucs(s)
    old = RobotStop(line_num=1, requested_at=datetime(2026, 12, 1, 9, 0), id=1)
    new = RobotStop(line_num=2, requested_at=datetime(2026, 12, 1, 9, 1), id=2)
    s.uow.robot_stops.items = {1: old, 2: new}  # 고유 제약을 우회해 중복을 직접 넣음

    released = await release.execute()
    assert released.id == 2
    assert {x.status for x in s.uow.robot_stops.items.values()} == {"released"}
    assert await get_active.execute() is None
    task = await _robot_uc(s).execute()
    assert task.stop is False and task.reset_id == 2  # 가장 최근 정지 기준으로 reset 한 번


@pytest.mark.asyncio
async def test_reset_request_survives_bridge_restart():
    """브리지가 꺼진 동안 해제돼도, reset 할 일은 서버에 남아 재시작한 브리지의 첫 polling 에 내려간다."""
    s = await _fueling_station()
    request, ack, release, _ = _ucs(s)
    stop = await request.execute(1, None)
    await ack.execute(stop.id, True, "ok")
    await release.execute()  # 이 사이 브리지는 꺼져 있었다고 가정
    for _ in range(3):  # 몇 번을 물어도 reset 확인 전까지 계속 reset_id
        task = await _robot_uc(s).execute()
        assert (task.reset_id, task.start) == (stop.id, False)


@pytest.mark.asyncio
async def test_mark_reset_rules():
    s = await _fueling_station()
    request, _, release, _ = _ucs(s)
    mark = MarkResetUseCase(s.uow, s.clock)
    stop = await request.execute(1, None)
    with pytest.raises(RobotStopNotReleased):
        await mark.execute(stop.id)  # 해제 전에는 reset 보고를 받지 않는다 (아직 멈춰 있어야 함)
    with pytest.raises(RobotStopNotFoundError):
        await mark.execute(999)
    await release.execute()
    first = await mark.execute(stop.id)
    s.clock.tick(5)
    again = await mark.execute(stop.id)  # 보고가 두 번 와도 처음 시각 유지
    assert again.reset_at == first.reset_at
