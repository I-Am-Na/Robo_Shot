class AlertNotFoundError(Exception):
    def __init__(self, alert_id: int):
        super().__init__(f"alert not found: {alert_id}")
        self.alert_id = alert_id


class InvalidAlertTransition(Exception):
    def __init__(self, alert_id: int | None, current: str, requested: str):
        super().__init__(f"alert {alert_id}: cannot change status {current} -> {requested}")
        self.current = current
        self.requested = requested
