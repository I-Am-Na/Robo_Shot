from datetime import datetime

from pydantic import BaseModel


class RaiseAlertInput(BaseModel):
    kind: str  # help | emergency (fault 는 서버가 만든다)
    line_num: int
    car_num: str | None = None
    message: str | None = None


class AlertDetail(BaseModel):
    id: int
    kind: str
    line_num: int
    car_num: str | None
    message: str | None
    status: str
    created_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
