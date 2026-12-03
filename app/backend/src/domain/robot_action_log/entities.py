from dataclasses import dataclass
from datetime import datetime

SUCCEEDED, FAILED = "succeeded", "failed"

STEP_NAMES: dict[int, str] = {
    1: "커버 열기", 2: "캡 열기", 3: "캡 보관", 4: "노즐 집기", 5: "노즐 넣기",
    7: "노즐 반납", 8: "캡 집기", 9: "캡 닫기", 10: "커버 닫기",
}  # DISPENSE(6)·HOME(11) 제외
LOGGED_STEP_INDEXES = tuple(sorted(STEP_NAMES))  # (1,2,3,4,5,7,8,9,10)
STEP_SEQ: dict[int, int] = {step: i + 1 for i, step in enumerate(LOGGED_STEP_INDEXES)}  # 1..9


@dataclass
class RobotActionLog:
    """로봇 주유 단계별 이력 1행(append-only). 주유 1건(robot_action)에 최대 9개."""

    robot_action_id: int
    step_index: int
    step_seq: int
    step_name: str
    status: str
    completed_at: datetime
    message: str | None = None
    id: int | None = None
