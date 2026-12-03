from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class CreateRobotActionLogInput(BaseModel):
    step_index: int
    status: Literal["succeeded", "failed"]
    message: str | None = None


class RobotActionLogDetail(BaseModel):
    id: int
    robot_action_id: int
    step_index: int
    step_seq: int
    step_name: str
    status: str
    message: str | None
    completed_at: datetime
