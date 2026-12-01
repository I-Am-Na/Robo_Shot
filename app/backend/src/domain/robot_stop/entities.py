from dataclasses import dataclass
from datetime import datetime

from src.domain.robot_stop.exceptions import RobotStopAlreadyReleased, RobotStopNotReleased

# status
REQUESTED = "requested"  # 키오스크가 정지를 요청함 (로봇 응답 전)
CONFIRMED = "confirmed"  # 로봇이 정지 서비스에 success=true 로 답함 → 화면에 '멈췄습니다'
FAILED = "failed"  # 로봇이 정지에 실패했다고 답함 (또는 정지 서비스가 없음) → 현장 비상 정지 필요
RELEASED = "released"  # 관리자가 대시보드에서 해제함 → 브리지가 로봇 reset
ACTIVE_STATUSES = (REQUESTED, CONFIRMED, FAILED)


@dataclass
class RobotStop:
    """화면 긴급 정지 1건. 로봇은 1대라 진행 중(해제 전) 정지는 항상 최대 1건.

        requested --로봇 응답--> confirmed | failed --(로봇 재시도 응답)--> confirmed | failed
        (해제 전 어느 상태든) --관리자 해제--> released --로봇 reset 확인--> (reset_at 기록)
    '멈췄다'는 로봇의 응답(confirmed)으로만 정한다. 화면이 스스로 판단하지 않는다.
    해제 전 정지가 최대 1건인 것은 저장소가 DB 고유 제약으로 보장한다 (동시 요청 경쟁 포함).
    """

    line_num: int
    requested_at: datetime
    car_num: str | None = None
    status: str = REQUESTED
    message: str | None = None  # 로봇 응답 메시지
    acked_at: datetime | None = None
    released_at: datetime | None = None
    reset_at: datetime | None = None  # 해제 후 로봇이 /robo_shot/robot/reset 을 마쳤다고 보고한 시각
    id: int | None = None

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    @property
    def reset_pending(self) -> bool:
        """해제됐지만 로봇 reset 확인 전: 로봇은 아직 정지 상태일 수 있다 (주유를 내주면 STOPPED 로 실패)."""
        return self.status == RELEASED and self.reset_at is None

    def mark_reset(self, now: datetime) -> None:
        """로봇이 reset 을 마쳤다고 보고. 해제 전이면 거절 (아직 멈춰 있어야 함). 여러 번 와도 처음 시각 유지."""
        if self.is_active:
            raise RobotStopNotReleased(self.id)
        if self.reset_at is None:
            self.reset_at = now

    def acknowledge(self, stopped: bool, message: str | None, now: datetime) -> None:
        """로봇의 정지 응답. 한 번 멈춤이 확인되면 이후 실패 응답으로 되돌리지 않는다 (재시도 중 오류 등)."""
        if not self.is_active:
            raise RobotStopAlreadyReleased(self.id)
        if stopped:
            self.status = CONFIRMED
        elif self.status != CONFIRMED:
            self.status = FAILED
        self.message = message
        self.acked_at = now

    def release(self, now: datetime) -> None:
        if not self.is_active:
            raise RobotStopAlreadyReleased(self.id)
        self.status = RELEASED
        self.released_at = now
