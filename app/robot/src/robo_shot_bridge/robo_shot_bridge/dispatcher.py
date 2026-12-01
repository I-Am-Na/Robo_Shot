"""polling 결과로 언제 주유를 시작할지 정하는 순수 로직 (ROS 의존 없음, 단위 테스트 대상).

규칙
- 한 번에 1대만 주유한다 (로봇 1대).
- 주유 중이거나 완료 보고가 남아 있으면 새 주유를 시작하지 않는다.
- 서버는 완료 보고 전까지 같은 차량을 계속 start=true로 내려주므로, 같은 차량을 두 번 시작하지 않는다.
- 주유에 실패한 차량은 자동으로 다시 시작하지 않는다 (사람이 확인 후 clear_failed).
"""

from robo_shot_bridge.server_client import RobotTask


class Dispatcher:
    def __init__(self) -> None:
        self.active_car: str | None = None  # 액션 전송~결과 수신 중인 차량
        self.pending_complete: str | None = None  # 주유는 끝났지만 서버에 완료 보고가 안 된 차량
        self.failed_cars: set[str] = set()

    @property
    def busy(self) -> bool:
        return self.active_car is not None or self.pending_complete is not None

    def next_goal(self, task: RobotTask) -> RobotTask | None:
        """이번 polling 결과로 주유를 시작해야 하면 task를, 아니면 None."""
        if self.busy or not task.start or not task.car_num:
            return None
        if task.car_num in self.failed_cars:
            return None
        if task.line_num not in (1, 2) or not task.fuel_type or not task.amount:
            return None
        return task

    def on_goal_sent(self, car_num: str) -> None:
        self.active_car = car_num

    def on_goal_rejected(self, car_num: str) -> None:
        """로봇이 거절(예: 이미 주유 중). 다음 polling에서 다시 시도한다."""
        if self.active_car == car_num:
            self.active_car = None

    def on_fueling_finished(self, car_num: str, success: bool) -> None:
        if self.active_car == car_num:
            self.active_car = None
        if success:
            self.pending_complete = car_num
        else:
            self.failed_cars.add(car_num)

    def on_complete_reported(self, car_num: str) -> None:
        if self.pending_complete == car_num:
            self.pending_complete = None

    def clear_failed(self, car_num: str) -> None:
        self.failed_cars.discard(car_num)


def result_amounts(success: bool, dispensed_amount: float, dispensed_liters: float) -> dict:
    """주유 결과를 서버 기록(robot_action)에 보낼 값.

    실패·취소일 때 0은 보내지 않는다: 누적 주유량은 줄지 않으므로, 결과가 비어 있으면(예: 로봇이 빈
    결과로 abort) 서버에 남은 마지막 진행값을 그대로 둔다.
    """
    amount, liters = int(dispensed_amount), round(float(dispensed_liters), 2)
    if success:
        return {"dispensed_amount": amount, "dispensed_liters": liters}
    out = {}
    if amount > 0:
        out["dispensed_amount"] = amount
    if liters > 0:
        out["dispensed_liters"] = liters
    return out


class StopControl:
    """화면 긴급 정지를 로봇에 전달하는 순수 로직 (ROS 의존 없음, 단위 테스트 대상).

    - 서버 polling 에 stop=true 가 오면 /robo_shot/robot/stop 을 부른다 (같은 stop_id 는 성공할 때까지만).
      실패하면 retry_s 뒤 다시 부른다 (서버에는 그때마다 결과를 보고).
    - 관리자가 해제해서 stop=false 가 되면, 우리가 한 번이라도 정지를 보냈을 때만 /robo_shot/robot/reset 을 부른다.
      reset 이 거절되면(동작이 아직 안 끝남 등) 다음 polling 에서 다시 부른다.
    - 서비스 호출이 진행 중이면 새로 부르지 않는다.
    """

    def __init__(self, retry_s: float = 3.0) -> None:
        self.retry_s = retry_s
        self.confirmed_id: int | None = None  # 로봇이 멈췄다고 답한 stop_id
        self.robot_stopped = False  # 정지를 보낸 적이 있어 해제 때 reset 이 필요함
        self.in_flight = False
        self._last_fail_at: float | None = None
        self._last_fail_id: int | None = None

    @property
    def holding(self) -> bool:
        """정지 상태: 새 주유를 시작하지 않는다."""
        return self.robot_stopped or self.in_flight

    def next_call(self, stop: bool, stop_id: int | None, now: float) -> str | None:
        """이번 polling 에서 부를 서비스: 'stop' | 'reset' | None."""
        if self.in_flight:
            return None
        if stop:
            if stop_id is None or stop_id == self.confirmed_id:
                return None
            if self._last_fail_id == stop_id and self._last_fail_at is not None and now - self._last_fail_at < self.retry_s:
                return None
            return "stop"
        if self.robot_stopped:
            return "reset"
        return None

    def on_call_sent(self) -> None:
        self.in_flight = True

    def on_stop_result(self, stop_id: int, success: bool, now: float) -> None:
        self.in_flight = False
        self.robot_stopped = True  # 성공·실패 상관없이 정지를 보냈으므로 해제 때 reset 한다
        if success:
            self.confirmed_id = stop_id
            self._last_fail_id = self._last_fail_at = None
        else:
            self._last_fail_id, self._last_fail_at = stop_id, now

    def on_reset_result(self, success: bool) -> None:
        self.in_flight = False
        if success:
            self.robot_stopped = False
