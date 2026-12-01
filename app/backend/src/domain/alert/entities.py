from dataclasses import dataclass
from datetime import datetime

from src.domain.alert.exceptions import InvalidAlertTransition

# kind: 누가 왜 불렀나
KIND_HELP = "help"  # 손님이 [도움 요청]
KIND_EMERGENCY = "emergency"  # 손님이 긴급 정지 화면에서 [관리자 호출]
KIND_FAULT = "fault"  # 로봇 주유 실패 (서버가 자동으로 만든다)
KINDS = (KIND_HELP, KIND_EMERGENCY, KIND_FAULT)

# status
OPEN = "open"  # 알림만 감 (아직 아무도 확인 안 함)
ACKNOWLEDGED = "acknowledged"  # 관리자가 확인함 (가는 중)
RESOLVED = "resolved"  # 처리 끝
ACTIVE_STATUSES = (OPEN, ACKNOWLEDGED)

# 같은 라인에 진행 중 알림이 있을 때 더 급한 쪽으로 올린다
_PRIORITY = {KIND_HELP: 0, KIND_FAULT: 1, KIND_EMERGENCY: 2}


@dataclass
class Alert:
    """관리자 호출 1건. 상태 흐름:

        open --확인--> acknowledged --처리--> resolved
        open --------------처리-------------> resolved
    끝난(resolved) 알림은 바꿀 수 없다.
    """

    kind: str
    line_num: int
    created_at: datetime
    car_num: str | None = None
    message: str | None = None
    status: str = OPEN
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None
    id: int | None = None

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    def acknowledge(self, now: datetime) -> None:
        if self.status != OPEN:
            raise InvalidAlertTransition(self.id, self.status, ACKNOWLEDGED)
        self.status = ACKNOWLEDGED
        self.acknowledged_at = now

    def resolve(self, now: datetime) -> None:
        if self.status == RESOLVED:
            raise InvalidAlertTransition(self.id, self.status, RESOLVED)
        self.status = RESOLVED
        self.resolved_at = now

    def merge(self, kind: str, car_num: str | None, message: str | None) -> bool:
        """같은 라인에서 또 불렀을 때: 새 알림 대신 이 알림을 갱신한다 (버튼 연타·중복 방지).

        더 급한 종류(도움 < 실패 < 긴급)면 종류를 올리고, 확인됐던 알림이라도 다시 '안 읽음'으로 돌려
        관리자가 새로 보게 한다. 바뀐 게 있으면 True.
        """
        changed = False
        if _PRIORITY.get(kind, 0) > _PRIORITY.get(self.kind, 0):
            self.kind = kind
            self.status = OPEN
            self.acknowledged_at = None
            changed = True
        if car_num and car_num != self.car_num:
            self.car_num = car_num
            changed = True
        if message and message != self.message:
            self.message = message
            changed = True
        return changed
