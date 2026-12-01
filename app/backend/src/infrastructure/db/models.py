from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Integer, SmallInteger, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from src.domain.car.value_objects import FuelType


class Base(DeclarativeBase):
    pass


class CarModel(Base):
    """차량 정보. car_num 당 1행."""

    __tablename__ = "car"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    car_num: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="차량번호")
    is_line: Mapped[bool] = mapped_column(Boolean, nullable=False, comment="라인 여부")
    line_num: Mapped[int] = mapped_column(SmallInteger, nullable=False, comment="라인 번호(1 또는 2)")
    fuel_type: Mapped[FuelType | None] = mapped_column(
        Enum(FuelType, name="fuel_type", values_callable=lambda e: [m.value for m in e]),
        nullable=True,
        comment="유종(휘발유/경유). 신규 차량은 NULL",
    )
    status: Mapped[str | None] = mapped_column(
        String(50), nullable=True, index=True, comment="차량 상태(ready/waiting/done)"
    )
    status_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, comment="상태 변경 일시. 대기 순서 기준"
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="최종 갱신 일시")


class PaymentModel(Base):
    """차량 방문기록. 방문마다 1행."""

    __tablename__ = "payment"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    car_num: Mapped[str] = mapped_column(
        String(20), ForeignKey("car.car_num"), nullable=False, index=True, comment="차량번호"
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="금액")
    paid_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="방문 일시")


class RobotActionModel(Base):
    """로봇 주유 실행 기록. 주유 1건 = 1행."""

    __tablename__ = "robot_action"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    car_num: Mapped[str] = mapped_column(
        String(20), ForeignKey("car.car_num"), nullable=False, index=True, comment="차량번호"
    )
    line_num: Mapped[int] = mapped_column(SmallInteger, nullable=False, comment="주유 라인(1 또는 2)")
    fuel_type: Mapped[str] = mapped_column(String(10), nullable=False, comment="유종")
    amount: Mapped[int] = mapped_column(Integer, nullable=False, comment="결제 금액(원)")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, index=True,
        comment="requested | running | succeeded | failed | canceled | rejected",
    )
    step: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="현재(마지막) 단계")
    step_index: Mapped[int | None] = mapped_column(SmallInteger, nullable=True, comment="단계 번호(1부터)")
    step_count: Mapped[int | None] = mapped_column(SmallInteger, nullable=True, comment="전체 단계 수")
    message: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="결과 메시지·실패 이유")
    dispensed_amount: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="모의 주유 금액(원)")
    dispensed_liters: Mapped[float | None] = mapped_column(Float, nullable=True, comment="모의 주유량(L)")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="goal 전송 일시")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="로봇 수락(주유 시작) 일시")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="종료 일시")


class RobotStopModel(Base):
    """화면 긴급 정지. 해제 전(requested·confirmed·failed)은 최대 1건.

    MySQL에는 부분 고유 인덱스가 없어서 active_lock 으로 대신한다:
    해제 전이면 1, 해제되면 NULL. UNIQUE 인덱스는 NULL 은 여러 개 허용하고 1 은 하나만 허용하므로,
    동시에 두 요청이 들어와도 해제 전 정지는 DB가 1건으로 막는다.
    """

    __tablename__ = "robot_stop"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    line_num: Mapped[int] = mapped_column(SmallInteger, nullable=False, comment="요청한 라인(1 또는 2)")
    car_num: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="그때 차량번호")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, index=True, comment="requested | confirmed | failed | released"
    )
    message: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="로봇 정지 응답 메시지")
    requested_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="정지 요청 일시")
    acked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="로봇 응답 일시")
    released_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="관리자 해제 일시")
    reset_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="해제 후 로봇 reset 확인 일시")
    active_lock: Mapped[int | None] = mapped_column(
        SmallInteger, nullable=True, unique=True, comment="해제 전이면 1, 해제되면 NULL (해제 전 정지 최대 1건 보장)"
    )


class AlertModel(Base):
    """관리자 호출. 라인마다 진행 중(open·acknowledged)은 1건.

    active_lock: 진행 중이면 line_num, 끝나면 NULL. UNIQUE 라서 동시 요청이 와도 라인마다 1건으로 막힌다.
    """

    __tablename__ = "alert"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, comment="help | emergency | fault")
    line_num: Mapped[int] = mapped_column(SmallInteger, nullable=False, index=True, comment="라인(1 또는 2)")
    car_num: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="차량번호 (없으면 NULL)")
    message: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="실패 이유 등")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, index=True, comment="open | acknowledged | resolved"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="호출 일시")
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="관리자 확인 일시")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="처리 완료 일시")
    active_lock: Mapped[int | None] = mapped_column(
        SmallInteger, nullable=True, unique=True, comment="진행 중이면 line_num, 끝나면 NULL (라인마다 진행 중 1건 보장)"
    )
