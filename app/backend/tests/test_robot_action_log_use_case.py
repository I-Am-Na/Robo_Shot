from datetime import datetime, timedelta

import pytest

from src.application.robot_action.dto import CreateRobotActionInput
from src.application.robot_action.use_cases import CreateRobotActionUseCase
from src.application.robot_action_log.dto import CreateRobotActionLogInput
from src.application.robot_action_log.use_cases import CreateRobotActionLogUseCase, ListRobotActionLogsUseCase
from src.domain.car.entities import Car
from src.domain.robot_action.exceptions import RobotActionNotFoundError
from src.domain.robot_action_log.entities import LOGGED_STEP_INDEXES, STEP_NAMES
from tests.test_visit_car_use_case import Clock, FakeUnitOfWork

T0 = datetime(2026, 11, 27, 10, 0, 0)


def setup():
    uow = FakeUnitOfWork()
    uow.cars.items["11가1111"] = Car(id=1, car_num="11가1111", is_line=True, line_num=1, updated_at=T0)
    clock = Clock(T0)
    create_log = CreateRobotActionLogUseCase(uow, clock)
    return uow, clock, create_log


async def _create_action(uow, clock) -> int:
    action = await CreateRobotActionUseCase(uow, clock).execute(
        CreateRobotActionInput(car_num="11가1111", line_num=1, fuel_type="휘발유", amount=50000)
    )
    return action.id


@pytest.mark.asyncio
async def test_all_9_steps_create_rows_with_sequential_step_seq():
    uow, clock, create_log = setup()
    action_id = await _create_action(uow, clock)

    logs = []
    for step_index in LOGGED_STEP_INDEXES:
        clock.tick(1)
        log = await create_log.execute(action_id, CreateRobotActionLogInput(step_index=step_index, status="succeeded"))
        logs.append(log)

    assert len(logs) == 9
    assert [l.step_seq for l in logs] == list(range(1, 10))
    assert [l.step_index for l in logs] == list(LOGGED_STEP_INDEXES)
    for log in logs:
        assert log.step_name == STEP_NAMES[log.step_index]
        assert log.robot_action_id == action_id
        assert log.status == "succeeded"
    # 저장소에도 9개가 쌓였는지
    assert len(uow.robot_action_logs.items) == 9


@pytest.mark.asyncio
async def test_dispense_and_home_are_silently_ignored():
    uow, clock, create_log = setup()
    action_id = await _create_action(uow, clock)

    for skipped_step in (6, 11):
        result = await create_log.execute(
            action_id, CreateRobotActionLogInput(step_index=skipped_step, status="succeeded")
        )
        assert result is None

    assert uow.robot_action_logs.items == {}


@pytest.mark.asyncio
async def test_unknown_action_raises_not_found():
    uow, clock, create_log = setup()
    with pytest.raises(RobotActionNotFoundError):
        await create_log.execute(999, CreateRobotActionLogInput(step_index=1, status="succeeded"))


@pytest.mark.asyncio
async def test_failed_step_records_message():
    uow, clock, create_log = setup()
    action_id = await _create_action(uow, clock)
    log = await create_log.execute(
        action_id, CreateRobotActionLogInput(step_index=4, status="failed", message="gripper error")
    )
    assert (log.status, log.message, log.step_name) == ("failed", "gripper error", "노즐 집기")


@pytest.mark.asyncio
async def test_list_returns_action_summary_and_logs_sorted_by_step_seq():
    uow, clock, create_log = setup()
    action_id = await _create_action(uow, clock)

    # 일부러 순서를 흩어서 호출해도 조회 결과는 step_seq 오름차순이어야 한다
    for step_index in (5, 1, 10):
        clock.tick(1)
        await create_log.execute(action_id, CreateRobotActionLogInput(step_index=step_index, status="succeeded"))

    action, logs = await ListRobotActionLogsUseCase(uow).execute(action_id)
    assert action.id == action_id
    assert [l.step_index for l in logs] == [1, 5, 10]
    assert [l.step_seq for l in logs] == sorted(l.step_seq for l in logs)


@pytest.mark.asyncio
async def test_list_unknown_action_raises_not_found():
    uow, clock, create_log = setup()
    with pytest.raises(RobotActionNotFoundError):
        await ListRobotActionLogsUseCase(uow).execute(999)


@pytest.mark.asyncio
async def test_duplicate_step_call_does_not_error_in_use_case_level():
    """DB 유니크 제약은 인메모리 리포지토리에서 검증하지 않지만, 유스케이스 자체는 같은 단계를 두 번 보내도 예외 없이 처리한다
    (실제 DB에서는 UniqueConstraint 위반으로 막힌다)."""
    uow, clock, create_log = setup()
    action_id = await _create_action(uow, clock)
    await create_log.execute(action_id, CreateRobotActionLogInput(step_index=1, status="succeeded"))
    clock.tick(1)
    await create_log.execute(action_id, CreateRobotActionLogInput(step_index=1, status="succeeded"))
    assert len(uow.robot_action_logs.items) == 2  # 인메모리 저장소는 그냥 추가만 한다
