from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.alert.entities import ACTIVE_STATUSES, Alert
from src.domain.alert.exceptions import ActiveAlertExists
from src.domain.alert.repositories import AlertRepository
from src.domain.car.entities import Car
from src.domain.robot_stop.entities import ACTIVE_STATUSES as STOP_ACTIVE_STATUSES, RobotStop
from src.domain.robot_stop.exceptions import ActiveRobotStopExists
from src.domain.robot_stop.repositories import RobotStopRepository
from src.domain.car.repositories import CarRepository
from src.domain.payment.entities import Payment
from src.domain.payment.repositories import PaymentRepository
from src.domain.robot_action.entities import RobotAction
from src.domain.robot_action.repositories import RobotActionRepository
from src.infrastructure.db.models import AlertModel, CarModel, PaymentModel, RobotActionModel, RobotStopModel


def _to_entity(row: CarModel) -> Car:
    return Car(
        id=row.id,
        car_num=row.car_num,
        is_line=row.is_line,
        line_num=row.line_num,
        updated_at=row.updated_at,
        fuel_type=row.fuel_type,
        status=row.status,
        status_updated_at=row.status_updated_at,
    )


class SqlAlchemyCarRepository(CarRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def find_by_car_num(self, car_num: str) -> Car | None:
        row = await self._session.scalar(select(CarModel).where(CarModel.car_num == car_num))
        return _to_entity(row) if row is not None else None

    async def save(self, car: Car) -> Car:
        if car.id is None:
            row = CarModel(car_num=car.car_num)
            self._session.add(row)
        else:
            row = await self._session.get(CarModel, car.id)
        row.is_line = car.is_line
        row.line_num = car.line_num
        row.updated_at = car.updated_at
        row.fuel_type = car.fuel_type
        row.status = car.status
        row.status_updated_at = car.status_updated_at
        await self._session.flush()
        car.id = row.id
        return car

    async def list_recent(self, limit: int) -> list[Car]:
        rows = await self._session.scalars(
            select(CarModel).order_by(CarModel.updated_at.desc(), CarModel.id.desc()).limit(limit)
        )
        return [_to_entity(row) for row in rows]

    async def clear_all_statuses(self) -> int:
        res = await self._session.execute(
            update(CarModel).values(status=None, status_updated_at=None, fuel_type=None)
        )
        return res.rowcount

    async def delete_all(self) -> int:
        return (await self._session.execute(delete(CarModel))).rowcount

    async def list_by_status(self, status: str) -> list[Car]:
        rows = await self._session.scalars(
            select(CarModel)
            .where(CarModel.status == status)
            .order_by(CarModel.status_updated_at.asc(), CarModel.id.asc())
        )
        return [_to_entity(row) for row in rows]


class SqlAlchemyPaymentRepository(PaymentRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, payment: Payment) -> Payment:
        row = PaymentModel(car_num=payment.car_num, amount=payment.amount, paid_at=payment.paid_at)
        self._session.add(row)
        await self._session.flush()
        payment.id = row.id
        return payment

    async def delete_all(self) -> int:
        return (await self._session.execute(delete(PaymentModel))).rowcount

    async def find_latest_by_car_num(self, car_num: str) -> Payment | None:
        row = await self._session.scalar(
            select(PaymentModel)
            .where(PaymentModel.car_num == car_num)
            .order_by(PaymentModel.paid_at.desc(), PaymentModel.id.desc())
            .limit(1)
        )
        if row is None:
            return None
        return Payment(id=row.id, car_num=row.car_num, amount=row.amount, paid_at=row.paid_at)

    async def save(self, payment: Payment) -> Payment:
        row = await self._session.get(PaymentModel, payment.id)
        row.amount = payment.amount
        row.paid_at = payment.paid_at
        await self._session.flush()
        return payment


def _to_action(row: RobotActionModel) -> RobotAction:
    return RobotAction(
        id=row.id,
        car_num=row.car_num,
        line_num=row.line_num,
        fuel_type=row.fuel_type,
        amount=row.amount,
        status=row.status,
        step=row.step,
        step_index=row.step_index,
        step_count=row.step_count,
        message=row.message,
        dispensed_amount=row.dispensed_amount,
        dispensed_liters=row.dispensed_liters,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


_ACTION_FIELDS = (
    "car_num", "line_num", "fuel_type", "amount", "status", "step", "step_index", "step_count",
    "message", "dispensed_amount", "dispensed_liters", "created_at", "started_at", "finished_at",
)


class SqlAlchemyRobotActionRepository(RobotActionRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, action: RobotAction) -> RobotAction:
        row = RobotActionModel(**{f: getattr(action, f) for f in _ACTION_FIELDS})
        self._session.add(row)
        await self._session.flush()
        action.id = row.id
        return action

    async def get(self, action_id: int) -> RobotAction | None:
        row = await self._session.get(RobotActionModel, action_id)
        return _to_action(row) if row is not None else None

    async def save(self, action: RobotAction) -> RobotAction:
        row = await self._session.get(RobotActionModel, action.id)
        for f in _ACTION_FIELDS:
            setattr(row, f, getattr(action, f))
        await self._session.flush()
        return action

    async def delete_all(self) -> int:
        return (await self._session.execute(delete(RobotActionModel))).rowcount

    async def list_recent(self, limit: int, car_num: str | None = None) -> list[RobotAction]:
        stmt = select(RobotActionModel)
        if car_num:
            stmt = stmt.where(RobotActionModel.car_num == car_num)
        rows = await self._session.scalars(stmt.order_by(RobotActionModel.id.desc()).limit(limit))
        return [_to_action(row) for row in rows]


_ALERT_FIELDS = ("kind", "line_num", "car_num", "message", "status", "created_at", "acknowledged_at", "resolved_at")


def _alert_lock(alert: Alert) -> int | None:
    return alert.line_num if alert.is_active else None


def _to_alert(row: AlertModel) -> Alert:
    return Alert(id=row.id, **{f: getattr(row, f) for f in _ALERT_FIELDS})


class SqlAlchemyAlertRepository(AlertRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, alert: Alert) -> Alert:
        row = AlertModel(**{f: getattr(alert, f) for f in _ALERT_FIELDS}, active_lock=_alert_lock(alert))
        self._session.add(row)
        try:
            await self._session.flush()
        except IntegrityError as e:  # 같은 라인에 동시 요청이 먼저 진행 중 알림을 만들었다 (active_lock UNIQUE)
            raise ActiveAlertExists() from e
        alert.id = row.id
        return alert

    async def get(self, alert_id: int, for_update: bool = False) -> Alert | None:
        # 기본키로 한 행만 잠근다 (상태·라인 조건 잠금은 갭 잠금이 생겨 동시 생성과 교착될 수 있음)
        row = await self._session.get(AlertModel, alert_id, with_for_update=for_update, populate_existing=for_update)
        return _to_alert(row) if row is not None else None

    async def save(self, alert: Alert) -> Alert:
        row = await self._session.get(AlertModel, alert.id)
        for f in _ALERT_FIELDS:
            setattr(row, f, getattr(alert, f))
        row.active_lock = _alert_lock(alert)
        await self._session.flush()
        return alert

    async def find_active_by_line(self, line_num: int) -> Alert | None:
        stmt = (
            select(AlertModel)
            .where(AlertModel.line_num == line_num, AlertModel.status.in_(ACTIVE_STATUSES))
            .order_by(AlertModel.id.desc())
            .limit(1)
        )
        row = await self._session.scalar(stmt)
        return _to_alert(row) if row is not None else None

    async def list(self, active_only: bool, line_num: int | None, limit: int) -> list[Alert]:
        stmt = select(AlertModel)
        if active_only:
            stmt = stmt.where(AlertModel.status.in_(ACTIVE_STATUSES))
        if line_num is not None:
            stmt = stmt.where(AlertModel.line_num == line_num)
        rows = await self._session.scalars(stmt.order_by(AlertModel.id.desc()).limit(limit))
        return [_to_alert(row) for row in rows]

    async def delete_all(self) -> int:
        return (await self._session.execute(delete(AlertModel))).rowcount


_STOP_FIELDS = ("line_num", "car_num", "status", "message", "requested_at", "acked_at", "released_at", "reset_at")


def _to_stop(row: RobotStopModel) -> RobotStop:
    return RobotStop(id=row.id, **{f: getattr(row, f) for f in _STOP_FIELDS})


def _active_lock(stop: RobotStop) -> int | None:
    return 1 if stop.is_active else None


class SqlAlchemyRobotStopRepository(RobotStopRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, stop: RobotStop) -> RobotStop:
        row = RobotStopModel(**{f: getattr(stop, f) for f in _STOP_FIELDS}, active_lock=_active_lock(stop))
        self._session.add(row)
        try:
            await self._session.flush()
        except IntegrityError as e:  # 동시 요청이 먼저 해제 전 정지를 만들었다 (active_lock UNIQUE)
            raise ActiveRobotStopExists() from e
        stop.id = row.id
        return stop

    async def get(self, stop_id: int, for_update: bool = False) -> RobotStop | None:
        # 기본키로 한 행만 잠근다 (상태 조건 잠금은 갭 잠금이 생겨 동시 생성과 교착될 수 있음)
        row = await self._session.get(RobotStopModel, stop_id, with_for_update=for_update, populate_existing=for_update)
        return _to_stop(row) if row is not None else None

    async def save(self, stop: RobotStop) -> RobotStop:
        row = await self._session.get(RobotStopModel, stop.id)
        for f in _STOP_FIELDS:
            setattr(row, f, getattr(stop, f))
        row.active_lock = _active_lock(stop)
        await self._session.flush()
        return stop

    async def find_reset_pending(self) -> RobotStop | None:
        stmt = (
            select(RobotStopModel)
            .where(RobotStopModel.status == "released", RobotStopModel.reset_at.is_(None))
            .order_by(RobotStopModel.id.desc())
            .limit(1)
        )
        row = await self._session.scalar(stmt)
        return _to_stop(row) if row is not None else None

    async def list_active(self) -> list[RobotStop]:
        stmt = select(RobotStopModel).where(RobotStopModel.status.in_(STOP_ACTIVE_STATUSES)).order_by(RobotStopModel.id)
        return [_to_stop(row) for row in await self._session.scalars(stmt)]

    async def find_active(self) -> RobotStop | None:
        stmt = (
            select(RobotStopModel)
            .where(RobotStopModel.status.in_(STOP_ACTIVE_STATUSES))
            .order_by(RobotStopModel.id.desc())
            .limit(1)
        )
        row = await self._session.scalar(stmt)
        return _to_stop(row) if row is not None else None

    async def delete_all(self) -> int:
        return (await self._session.execute(delete(RobotStopModel))).rowcount
