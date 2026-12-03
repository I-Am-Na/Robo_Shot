from abc import ABC, abstractmethod

from src.domain.ad.repositories import AdProductRepository
from src.domain.alert.repositories import AlertRepository
from src.domain.car.repositories import CarRepository
from src.domain.payment.repositories import PaymentRepository
from src.domain.robot_action.repositories import RobotActionRepository
from src.domain.robot_action_log.repositories import RobotActionLogRepository
from src.domain.robot_stop.repositories import RobotStopRepository


class UnitOfWork(ABC):
    """여러 리포지토리 작업을 하나의 트랜잭션으로 묶는다."""

    cars: CarRepository
    payments: PaymentRepository
    robot_actions: RobotActionRepository
    robot_action_logs: RobotActionLogRepository
    alerts: AlertRepository
    robot_stops: RobotStopRepository
    ad_products: AdProductRepository

    @abstractmethod
    async def commit(self) -> None: ...

    @abstractmethod
    async def rollback(self) -> None: ...
