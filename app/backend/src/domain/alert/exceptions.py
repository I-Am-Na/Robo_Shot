class AlertNotFoundError(Exception):
    def __init__(self, alert_id: int):
        super().__init__(f"alert not found: {alert_id}")
        self.alert_id = alert_id


class InvalidAlertTransition(Exception):
    def __init__(self, alert_id: int | None, current: str, requested: str):
        super().__init__(f"alert {alert_id}: cannot change status {current} -> {requested}")
        self.current = current
        self.requested = requested


class ActiveAlertExists(Exception):
    """그 라인에 이미 진행 중 알림이 있어 새로 만들 수 없음 (동시 요청 경쟁). 저장소가 DB 고유 제약 위반을 이것으로 바꾼다."""
