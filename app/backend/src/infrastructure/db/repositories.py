from datetime import datetime
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.domain.ad.repositories import AdProductRepository
from src.domain.ad.value_objects import AdItem
from src.domain.alert.entities import ACTIVE_STATUSES, Alert
from src.domain.alert.repositories import AlertRepository
from src.domain.car.entities import Car
from src.domain.robot_stop.entities import ACTIVE_STATUSES as STOP_ACTIVE_STATUSES, RobotStop
from src.domain.robot_stop.repositories import RobotStopRepository
from src.domain.car.repositories import CarRepository
from src.domain.payment.entities import Payment
from src.domain.payment.repositories import PaymentRepository
from src.domain.robot_action.entities import RobotAction
from src.domain.robot_action.repositories import RobotActionRepository
from src.domain.robot_action_log.entities import RobotActionLog
from src.domain.robot_action_log.repositories import RobotActionLogRepository
from src.infrastructure.db.models import (
    AdProductModel,
    AlertModel,
    CarModel,
    PaymentModel,
    RobotActionLogModel,
    RobotActionModel,
    RobotStopModel,
)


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

    async def list_created_between(self, start: datetime, end: datetime) -> list[RobotAction]:
        rows = await self._session.scalars(
            select(RobotActionModel)
            .where(RobotActionModel.created_at >= start, RobotActionModel.created_at < end)
            .order_by(RobotActionModel.id)
        )
        return [_to_action(row) for row in rows]

    async def list_recent(self, limit: int, car_num: str | None = None) -> list[RobotAction]:
        stmt = select(RobotActionModel)
        if car_num:
            stmt = stmt.where(RobotActionModel.car_num == car_num)
        rows = await self._session.scalars(stmt.order_by(RobotActionModel.id.desc()).limit(limit))
        return [_to_action(row) for row in rows]


_LOG_FIELDS = ("robot_action_id", "step_index", "step_seq", "step_name", "status", "message", "completed_at")


def _to_log(row: RobotActionLogModel) -> RobotActionLog:
    return RobotActionLog(id=row.id, **{f: getattr(row, f) for f in _LOG_FIELDS})


class SqlAlchemyRobotActionLogRepository(RobotActionLogRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, log: RobotActionLog) -> RobotActionLog:
        row = RobotActionLogModel(**{f: getattr(log, f) for f in _LOG_FIELDS})
        self._session.add(row)
        await self._session.flush()
        log.id = row.id
        return log

    async def list_by_action(self, robot_action_id: int) -> list[RobotActionLog]:
        rows = await self._session.scalars(
            select(RobotActionLogModel)
            .where(RobotActionLogModel.robot_action_id == robot_action_id)
            .order_by(RobotActionLogModel.step_seq)
        )
        return [_to_log(row) for row in rows]

    async def delete_all(self) -> int:
        return (await self._session.execute(delete(RobotActionLogModel))).rowcount


_ALERT_FIELDS = ("kind", "line_num", "car_num", "message", "status", "created_at", "acknowledged_at", "resolved_at")


def _to_alert(row: AlertModel) -> Alert:
    return Alert(id=row.id, **{f: getattr(row, f) for f in _ALERT_FIELDS})


class SqlAlchemyAlertRepository(AlertRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_or_create_active(self, alert: Alert) -> Alert:
        stmt = insert(AlertModel).values(**{f: getattr(alert, f) for f in _ALERT_FIELDS})
        await self._session.execute(stmt.on_duplicate_key_update(id=AlertModel.id))
        row = (await self._session.scalars(
            select(AlertModel).where(AlertModel.active_line == alert.line_num).with_for_update()
        )).one()
        return _to_alert(row)

    async def get(self, alert_id: int) -> Alert | None:
        row = await self._session.get(AlertModel, alert_id, with_for_update=True, populate_existing=True)
        return _to_alert(row) if row is not None else None

    async def save(self, alert: Alert) -> Alert:
        row = await self._session.get(AlertModel, alert.id)
        for f in _ALERT_FIELDS:
            setattr(row, f, getattr(alert, f))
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


_STOP_FIELDS = ("line_num", "car_num", "status", "message", "requested_at", "acked_at", "released_at", "reset_pending")


def _to_stop(row: RobotStopModel) -> RobotStop:
    return RobotStop(id=row.id, **{f: getattr(row, f) for f in _STOP_FIELDS})


class SqlAlchemyRobotStopRepository(RobotStopRepository):
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_or_create_active(self, stop: RobotStop) -> RobotStop:
        stmt = insert(RobotStopModel).values(**{f: getattr(stop, f) for f in _STOP_FIELDS})
        await self._session.execute(stmt.on_duplicate_key_update(id=RobotStopModel.id))
        row = (await self._session.scalars(
            select(RobotStopModel).where(RobotStopModel.active_slot == 1).with_for_update()
        )).one()
        return _to_stop(row)

    async def get(self, stop_id: int) -> RobotStop | None:
        row = await self._session.get(RobotStopModel, stop_id, with_for_update=True, populate_existing=True)
        return _to_stop(row) if row is not None else None

    async def save(self, stop: RobotStop) -> RobotStop:
        row = await self._session.get(RobotStopModel, stop.id)
        for f in _STOP_FIELDS:
            setattr(row, f, getattr(stop, f))
        await self._session.flush()
        return stop

    async def find_active(self) -> RobotStop | None:
        stmt = (
            select(RobotStopModel)
            .where(RobotStopModel.status.in_(STOP_ACTIVE_STATUSES))
            .order_by(RobotStopModel.id.desc())
            .limit(1)
        )
        row = await self._session.scalar(stmt)
        return _to_stop(row) if row is not None else None

    async def pending_reset_id(self) -> int | None:
        # A newer stop supersedes any earlier reset command.
        row = await self._session.scalar(select(RobotStopModel).order_by(RobotStopModel.id.desc()).limit(1))
        return row.id if row and row.reset_pending else None

    async def delete_all(self) -> int:
        return (await self._session.execute(delete(RobotStopModel))).rowcount


def _to_ad_item(row: AdProductModel) -> AdItem:
    return AdItem(
        id=row.id,
        search_document=row.search_document,
        product_name=row.product_name,
        category=row.category,
        price=row.price,
        image_url=row.image_url,
        video_url=row.video_url,
        ad_copy_hint=row.ad_copy_hint,
        fallback_tts_template=row.fallback_tts_template,
    )


class SqlAlchemyAdProductRepository(AdProductRepository):
    """MySQL ad_product 테이블 SQLAlchemy 리포지토리."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def list_all(self, *, active_only: bool = True) -> list[AdItem]:
        stmt = select(AdProductModel).order_by(AdProductModel.id.asc())
        if active_only:
            stmt = stmt.where(AdProductModel.is_active.is_(True))
        rows = (await self._session.scalars(stmt)).all()
        return [_to_ad_item(row) for row in rows]

    async def get_active_by_ids(self, ad_ids: list[str]) -> dict[str, AdItem]:
        cleaned = [str(ad_id).strip() for ad_id in ad_ids if str(ad_id).strip()]
        if not cleaned:
            return {}
        stmt = select(AdProductModel).where(
            AdProductModel.id.in_(cleaned),
            AdProductModel.is_active.is_(True),
        )
        rows = (await self._session.scalars(stmt)).all()
        return {row.id: _to_ad_item(row) for row in rows}

    async def upsert_many(self, items: list[AdItem], *, updated_at: datetime) -> int:
        if not items:
            return 0
        deduped: dict[str, AdItem] = {item.id: item for item in items}
        ids = list(deduped.keys())
        existing_rows = (
            await self._session.scalars(select(AdProductModel).where(AdProductModel.id.in_(ids)))
        ).all()
        existing = {row.id: row for row in existing_rows}

        for ad_id, item in deduped.items():
            row = existing.get(ad_id)
            if row is None:
                self._session.add(
                    AdProductModel(
                        id=item.id,
                        product_name=item.product_name,
                        category=item.category,
                        price=item.price,
                        search_document=item.search_document,
                        image_url=item.image_url,
                        video_url=item.video_url,
                        ad_copy_hint=item.ad_copy_hint,
                        fallback_tts_template=item.fallback_tts_template,
                        is_active=True,
                        updated_at=updated_at,
                    )
                )
            else:
                row.product_name = item.product_name
                row.category = item.category
                row.price = item.price
                row.search_document = item.search_document
                row.image_url = item.image_url
                row.video_url = item.video_url
                row.ad_copy_hint = item.ad_copy_hint
                row.fallback_tts_template = item.fallback_tts_template
                row.is_active = True
                row.updated_at = updated_at

        await self._session.flush()
        return len(deduped)

    async def set_active(self, ad_id: str, is_active: bool, *, updated_at: datetime) -> bool:
        result = await self._session.execute(
            update(AdProductModel)
            .where(AdProductModel.id == ad_id)
            .values(is_active=is_active, updated_at=updated_at)
        )
        await self._session.flush()
        return result.rowcount > 0

    async def count(self, *, active_only: bool = False) -> int:
        stmt = select(func.count()).select_from(AdProductModel)
        if active_only:
            stmt = stmt.where(AdProductModel.is_active.is_(True))
        return int((await self._session.scalar(stmt)) or 0)
