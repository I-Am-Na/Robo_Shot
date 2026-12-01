from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from src.domain.car.value_objects import FuelType


class VisitCarInput(BaseModel):
    car_num: str
    is_line: bool
    line_num: Literal[1, 2]
    fuel_type: FuelType | None = None


class VisitCarOutput(BaseModel):
    success: bool
    message: str
    status: str | None = None


class CompleteFuelingOutput(BaseModel):
    success: bool
    message: str
    next_car_num: str | None = None  # 이어서 ready가 된 차량. 없으면 None


class LeaveCarOutput(BaseModel):
    success: bool
    message: str  # left | ignored (주유 중)
    status: str | None = None
    next_car_num: str | None = None  # 이 차량이 ready였다면 이어서 ready가 된 차량


class CarSummary(BaseModel):
    car_num: str
    is_line: bool
    line_num: int
    fuel_type: FuelType | None
    status: str | None
    updated_at: datetime
    status_updated_at: datetime | None


class RobotTask(BaseModel):
    start: bool  # True면 주유 시작
    car_num: str | None = None
    line_num: int | None = None
    fuel_type: FuelType | None = None
    amount: int | None = None
    unit_price: float | None = None  # 모의 주유 단가(원/L)
    stop: bool = False  # True면 화면 긴급 정지 중: 로봇은 /robo_shot/robot/stop 을 호출하고 결과를 보고한다
    stop_id: int | None = None
    reset_id: int | None = None  # 해제됐으니 로봇 reset 후 PUT /robot/stop/{reset_id}/reset 으로 보고할 정지
