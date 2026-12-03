import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta

from src.application.car.dto import (
    CarSummary,
    CompleteFuelingOutput,
    LeaveCarOutput,
    RobotTask,
    VisitCarInput,
    VisitCarOutput,
)
from src.application.alert.use_cases import resolve_robot_alerts
from src.application.unit_of_work import UnitOfWork
from src.domain.car.entities import Car
from src.domain.car.exceptions import CarNotFoundError
from src.domain.payment.exceptions import PaymentExpiredError
from src.domain.car.value_objects import (
    BUSY_STATUSES,
    STATUS_DONE,
    STATUS_PAID,
    STATUS_READY,
    STATUS_WAITING,
    FuelType,
)
from src.domain.payment.entities import Payment
from src.domain.robot_action.entities import REJECTED


class VisitCarUseCase:
    """차량 감지(YOLO) 처리.

    - car: car_num 기준으로 없으면 생성, 있으면 업데이트
    - payment(방문기록): 라인에 정상 진입해 대기열에 들어갈 때만 1건 추가.
      같은 차량을 다시 보내는 요청(비전 재전송)으로는 쌓이지 않는다.
    - 대기열: 라인에 정상 진입한 차량은 ready(로봇이 비어 있음) 또는 waiting(앞 차량 주유 중)이 된다.
      이미 대기열에 있는 차량은 상태를 바꾸지 않는다.

    queue_lock: 1번·2번 라인에서 동시에 차량이 들어와도 ready가 2대가 되지 않도록
    대기열 판단과 저장을 직렬화한다. (uvicorn 워커 1개 기준)
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Callable[[], datetime],
        queue_lock: asyncio.Lock,
        done_window: timedelta,
    ):
        self._uow = uow
        self._clock = clock
        self._lock = queue_lock
        self._done_window = done_window

    async def execute(self, data: VisitCarInput) -> VisitCarOutput:
        async with self._lock:
            now = self._clock()
            try:
                car = await self._uow.cars.find_by_car_num(data.car_num)
                if car is None:
                    car = Car.register(
                        car_num=data.car_num,
                        is_line=data.is_line,
                        line_num=data.line_num,
                        detected_at=now,
                        fuel_type=data.fuel_type,
                    )
                    message = "created"
                else:
                    car.update(
                        is_line=data.is_line,
                        line_num=data.line_num,
                        updated_at=now,
                        fuel_type=data.fuel_type,
                    )
                    message = "updated"

                new_visit = car.should_enter_queue(now, self._done_window)
                if new_visit:
                    robot_busy = False
                    for busy_status in BUSY_STATUSES:
                        if await self._uow.cars.list_by_status(busy_status):
                            robot_busy = True
                            break
                    car.enter_queue(robot_busy=robot_busy, now=now)

                await self._uow.cars.save(car)
                if new_visit:
                    await self._uow.payments.add(Payment(car_num=car.car_num, paid_at=now))
                await self._uow.commit()
            except Exception:
                await self._uow.rollback()
                raise
        return VisitCarOutput(success=True, message=message, status=car.status)


class CompleteFuelingUseCase:
    """주유 완료. 해당 차량은 done이 되고, 가장 먼저 기다린 waiting 차량이 ready가 된다."""

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime], queue_lock: asyncio.Lock):
        self._uow = uow
        self._clock = clock
        self._lock = queue_lock

    async def execute(self, car_num: str) -> CompleteFuelingOutput:
        async with self._lock:
            now = self._clock()
            try:
                car = await self._uow.cars.find_by_car_num(car_num)
                if car is None:
                    raise CarNotFoundError(car_num)
                if car.status == STATUS_DONE:
                    # 같은 완료 보고가 다시 옴 (응답이 늦어 브리지가 재시도 등): 바꿀 것 없이 성공으로 답한다.
                    # 409 로 답하면 브리지가 '완료 보고 대기'에서 영원히 못 빠져나와 다음 차를 받지 않는다.
                    await self._uow.rollback()
                    return CompleteFuelingOutput(success=True, message="already completed", next_car_num=None)
                car.complete_fueling(now)
                await self._uow.cars.save(car)
                # 이 차량의 주유 실패·긴급 정지 알림은 처리된 것 (관리자가 실패 차량을 완료 처리한 경우 등)
                await resolve_robot_alerts(self._uow, now, line_num=car.line_num, car_num=car.car_num)

                next_car = None
                waiting = await self._uow.cars.list_by_status(STATUS_WAITING)
                if waiting:
                    next_car = waiting[0]
                    next_car.promote(now)
                    await self._uow.cars.save(next_car)

                await self._uow.commit()
            except Exception:
                await self._uow.rollback()
                raise
        return CompleteFuelingOutput(
            success=True,
            message="fueling completed",
            next_car_num=next_car.car_num if next_car else None,
        )


class LeaveCarUseCase:
    """차량 라인 이탈 (비전이 일정 시간 못 보면 보고, 또는 관리자가 대기열에서 뺌).

    - ready/waiting 차량은 left가 되어 대기열에서 빠진다.
    - 빠진 차량이 ready였다면 가장 먼저 기다린 waiting 차량이 ready가 된다.
    - 주유 중(paid) 차량은 바꾸지 않는다.
    """

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime], queue_lock: asyncio.Lock):
        self._uow = uow
        self._clock = clock
        self._lock = queue_lock

    async def execute(self, car_num: str) -> LeaveCarOutput:
        async with self._lock:
            now = self._clock()
            try:
                car = await self._uow.cars.find_by_car_num(car_num)
                if car is None:
                    raise CarNotFoundError(car_num)
                was_ready = car.status == STATUS_READY
                if not car.leave(now):
                    return LeaveCarOutput(success=True, message="ignored", status=car.status)
                await self._uow.cars.save(car)

                next_car = None
                if was_ready:
                    waiting = await self._uow.cars.list_by_status(STATUS_WAITING)
                    if waiting:
                        next_car = waiting[0]
                        next_car.promote(now)
                        await self._uow.cars.save(next_car)

                await self._uow.commit()
            except Exception:
                await self._uow.rollback()
                raise
        return LeaveCarOutput(
            success=True,
            message="left",
            status=car.status,
            next_car_num=next_car.car_num if next_car else None,
        )


class ListCarsUseCase:
    """대시보드 polling용 차량 목록. 최근 감지된 차량부터."""

    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self, limit: int) -> list[CarSummary]:
        cars = await self._uow.cars.list_recent(limit)
        return [
            CarSummary(
                car_num=c.car_num,
                is_line=c.is_line,
                line_num=c.line_num,
                fuel_type=c.fuel_type,
                status=c.status,
                updated_at=c.updated_at,
                status_updated_at=c.status_updated_at,
            )
            for c in cars
        ]


class OrderFuelTypeUseCase:
    """음성 주문에서 인식한 유종을 저장한다. 금액은 저장하지 않는다(결제 QR에만 사용)."""

    def __init__(self, uow: UnitOfWork):
        self._uow = uow

    async def execute(self, car_num: str, fuel_type: FuelType) -> None:
        try:
            car = await self._uow.cars.find_by_car_num(car_num)
            if car is None:
                raise CarNotFoundError(car_num)
            car.order_fuel_type(fuel_type)
            await self._uow.cars.save(car)
            await self._uow.commit()
        except Exception:
            await self._uow.rollback()
            raise


class PayUseCase:
    """QR 결제 완료. 차량은 paid가 되고, 이번 방문기록(payment)에 결제 금액을 남긴다.

    paid 차량은 로봇이 GET /robot/task polling으로 받아 주유를 시작한다.
    """

    def __init__(self, uow: UnitOfWork, clock: Callable[[], datetime], queue_lock: asyncio.Lock):
        self._uow = uow
        self._clock = clock
        self._lock = queue_lock

    async def execute(
        self, car_num: str, fuel_type: FuelType, amount: int, expires_at: datetime | None = None
    ) -> None:
        """expires_at: 결제 QR 제한시간 (키오스크가 QR을 띄울 때 정함). 지났으면 PaymentExpiredError."""
        if expires_at is not None and self._clock() > expires_at:
            raise PaymentExpiredError(car_num, expires_at)
        async with self._lock:
            try:
                car = await self._uow.cars.find_by_car_num(car_num)
                if car is None:
                    raise CarNotFoundError(car_num)
                car.pay(fuel_type, self._clock())
                await self._uow.cars.save(car)

                payment = await self._uow.payments.find_latest_by_car_num(car_num)
                if payment is None:
                    await self._uow.payments.add(Payment(car_num=car_num, paid_at=self._clock(), amount=amount))
                else:
                    payment.amount = amount
                    await self._uow.payments.save(payment)
                await self._uow.commit()
            except Exception:
                await self._uow.rollback()
                raise


class GetRobotTaskUseCase:
    """로봇 polling: 결제가 끝나 주유를 시작해야 하는 차량이 있는지 알려준다."""

    def __init__(self, uow: UnitOfWork, unit_prices: dict[FuelType, float] | None = None):
        self._uow = uow
        self._unit_prices = unit_prices or {}

    async def _already_dispatched(self, car: Car) -> bool:
        """결제(paid가 된 시각) 이후 만든 로봇 기록이 있고, 로봇이 거절한 것이 아니면 True."""
        recent = await self._uow.robot_actions.list_recent(1, car_num=car.car_num)
        if not recent:
            return False
        action = recent[0]
        if car.status_updated_at is not None and action.created_at < car.status_updated_at:
            return False  # 지난 방문의 기록
        return action.status != REJECTED

    async def execute(self) -> RobotTask:
        stop = await self._uow.robot_stops.find_active()
        if stop is not None:
            # 긴급 정지 중: 새 주유는 내주지 않고 정지만 알린다 (관리자 해제 전까지)
            return RobotTask(start=False, stop=True, stop_id=stop.id)
        reset_id = await self._uow.robot_stops.pending_reset_id()
        if reset_id is not None:
            return RobotTask(start=False, reset_id=reset_id)
        paid = await self._uow.cars.list_by_status(STATUS_PAID)
        if not paid:
            return RobotTask(start=False)
        car = paid[0]
        if await self._already_dispatched(car):
            # 이번 결제로 이미 로봇이 맡은 차량(주유 중·끝남·실패·취소): 다시 내주지 않는다.
            # 브리지가 재시작돼 기억을 잃어도 같은 차를 두 번 주유하거나 실패한 차를 자동 재시작하지 않게 한다.
            # 실패·취소 차량은 관리자가 확인 후 완료 처리(PUT /car/{번호}/complete)해야 대기열이 넘어간다.
            return RobotTask(start=False)
        payment = await self._uow.payments.find_latest_by_car_num(car.car_num)
        return RobotTask(
            start=True,
            car_num=car.car_num,
            line_num=car.line_num,
            fuel_type=car.fuel_type,
            amount=payment.amount if payment else None,
            unit_price=self._unit_prices.get(car.fuel_type) if car.fuel_type else None,
        )
