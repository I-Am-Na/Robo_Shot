class RobotStopNotFoundError(Exception):
    def __init__(self, stop_id: int | None = None):
        super().__init__(f"robot stop not found: {stop_id}" if stop_id else "no active robot stop")
        self.stop_id = stop_id


class RobotStopAlreadyReleased(Exception):
    def __init__(self, stop_id: int | None):
        super().__init__(f"robot stop {stop_id} is already released")
        self.stop_id = stop_id
