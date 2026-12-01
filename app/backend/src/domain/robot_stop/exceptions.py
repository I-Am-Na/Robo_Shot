class RobotStopNotFoundError(Exception):
    def __init__(self, stop_id: int | None = None):
        super().__init__(f"robot stop not found: {stop_id}" if stop_id else "no active robot stop")
        self.stop_id = stop_id


class RobotStopAlreadyReleased(Exception):
    def __init__(self, stop_id: int | None):
        super().__init__(f"robot stop {stop_id} is already released")
        self.stop_id = stop_id


class ActiveRobotStopExists(Exception):
    """이미 해제 전 정지가 있어 새로 만들 수 없음 (동시 요청 경쟁). 저장소가 DB 고유 제약 위반을 이것으로 바꾼다."""


class RobotStopNotReleased(Exception):
    def __init__(self, stop_id: int | None):
        super().__init__(f"robot stop {stop_id} is not released yet")
        self.stop_id = stop_id
