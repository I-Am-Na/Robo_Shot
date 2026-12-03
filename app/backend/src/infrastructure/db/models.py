from datetime import datetime

from sqlalchemy import Boolean, Computed, DateTime, Enum, Float, ForeignKey, Integer, SmallInteger, String, Text, UniqueConstraint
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


class RobotActionLogModel(Base):
    """로봇 주유 단계별 이력. 단계가 끝날 때마다 1행씩 쌓인다(append-only).

    DISPENSE(6)·HOME(11)을 제외한 9단계(1,2,3,4,5,7,8,9,10)만 저장한다.
    """

    __tablename__ = "robot_action_log"
    __table_args__ = (UniqueConstraint("robot_action_id", "step_index", name="uq_robot_action_log_step"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    robot_action_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("robot_action.id"), nullable=False, index=True, comment="robot_action.id"
    )
    step_index: Mapped[int] = mapped_column(SmallInteger, nullable=False, comment="단계 번호(1,2,3,4,5,7,8,9,10)")
    step_seq: Mapped[int] = mapped_column(SmallInteger, nullable=False, comment="9단계 중 순번(1~9)")
    step_name: Mapped[str] = mapped_column(String(50), nullable=False, comment="단계명(한글)")
    status: Mapped[str] = mapped_column(String(10), nullable=False, comment="succeeded | failed")
    message: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="실패 이유 등")
    completed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="단계 완료 일시")


class RobotStopModel(Base):
    """화면 긴급 정지. 해제 전(requested·confirmed·failed)은 최대 1건."""

    __tablename__ = "robot_stop"

    reset_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")
    active_slot: Mapped[int | None] = mapped_column(SmallInteger, Computed("CASE WHEN status IN ('requested','confirmed','failed') THEN 1 END"), unique=True)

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


class AlertModel(Base):
    """관리자 호출. 라인마다 진행 중(open·acknowledged)은 1건."""

    __tablename__ = "alert"

    active_line: Mapped[int | None] = mapped_column(SmallInteger, Computed("CASE WHEN status IN ('open','acknowledged') THEN line_num END"), unique=True)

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


class AdProductModel(Base):
    """맞춤형 광고 상품 카탈로그 원본 (MySQL Source of Truth)."""

    __tablename__ = "ad_product"

    id: Mapped[str] = mapped_column(String(100), primary_key=True, comment="광고 상품 고유 ID")
    product_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="상품명")
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="", comment="카테고리")
    price: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="가격(원)")
    search_document: Mapped[str] = mapped_column(Text, nullable=False, comment="벡터 임베딩용 상품 설명 문서")
    image_url: Mapped[str] = mapped_column(String(500), nullable=False, default="", comment="웹 UI 표시용 이미지 URL")
    video_url: Mapped[str] = mapped_column(String(500), nullable=False, default="", comment="웹 UI 표시용 동영상 URL")
    ad_copy_hint: Mapped[str] = mapped_column(String(500), nullable=False, default="", comment="TTS 멘트 소구 포인트")
    fallback_tts_template: Mapped[str] = mapped_column(String(500), nullable=False, default="", comment="폴백 TTS 문구")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1", index=True, comment="판매·노출 여부")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="최종 수정 일시")
