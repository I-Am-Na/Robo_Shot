import pytest

from src.application.dev.use_cases import ResetDataUseCase
from src.application.robot_action.dto import CreateRobotActionInput
from src.application.robot_action.use_cases import CreateRobotActionUseCase
from src.domain.car.value_objects import FuelType
from tests.test_visit_car_use_case import Station, _pay_uc


async def _seed() -> Station:
    s = Station()
    await s.visit("11가1111")
    await s.visit("22나2222", line_num=2)
    await _pay_uc(s).execute("11가1111", FuelType.GASOLINE, 50000)
    await CreateRobotActionUseCase(s.uow, s.clock).execute(
        CreateRobotActionInput(car_num="11가1111", line_num=1, fuel_type="휘발유", amount=50000)
    )
    return s


@pytest.mark.asyncio
async def test_reset_status_keeps_cars_and_payments():
    s = await _seed()
    result = await ResetDataUseCase(s.uow).execute("status")
    assert (result.cars, result.payments, result.robot_actions) == (2, 0, 1)
    assert {c.car_num: (c.status, c.fuel_type) for c in s.uow.cars.items.values()} == {
        "11가1111": (None, None), "22나2222": (None, None),
    }
    assert len(s.uow.payments.items) == 2
    assert s.uow.robot_actions.items == {}
    # 초기화 후 다시 들어오면 처음처럼 ready
    assert (await s.visit("22나2222", line_num=2)).status == "ready"


@pytest.mark.asyncio
async def test_reset_all_deletes_everything():
    s = await _seed()
    result = await ResetDataUseCase(s.uow).execute("all")
    assert (result.cars, result.payments, result.robot_actions) == (2, 2, 1)
    assert s.uow.cars.items == {} and s.uow.payments.items == [] and s.uow.robot_actions.items == {}
    assert s.uow.committed
