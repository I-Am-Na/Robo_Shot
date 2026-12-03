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
        self.robot_blocked = False  # 로봇(주유 순서 노드)이 고장·정지 상태: reset 전까지 새 주유를 보내지 않는다
        # 로봇이 거절했지만 서버 기록(robot_action)을 아직 rejected 로 못 바꾼 것: car_num -> action_id.
        # 서버는 requested 기록이 남은 차량을 다시 내주지 않으므로, 저장될 때까지 갱신을 다시 보낸다.
        self.pending_rejects: dict[str, int] = {}

    @property
    def busy(self) -> bool:
        return self.active_car is not None or self.pending_complete is not None

    def next_goal(self, task: RobotTask) -> RobotTask | None:
        """이번 polling 결과로 주유를 시작해야 하면 task를, 아니면 None."""
        if self.busy or self.robot_blocked or not task.start or not task.car_num:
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

    def keep_reject(self, car_num: str, action_id: int) -> None:
        """거절 기록을 서버에 저장할 때까지 보관 (저장되면 reject_saved)."""
        self.pending_rejects[car_num] = action_id

    def reject_saved(self, car_num: str) -> None:
        self.pending_rejects.pop(car_num, None)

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

    def on_complete_refused(self, car_num: str) -> None:
        """서버가 완료 보고를 영영 받을 수 없다고 답함 (404 차량 없음 · 409 완료할 수 없는 상태).

        다시 보내도 같은 답이므로 보고 대기를 끝낸다. 그대로 두면 busy 가 풀리지 않아 다음 차를 받지 못한다.
        """
        self.on_complete_reported(car_num)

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
    - reset 은 서버가 시킬 때만 한다: 관리자가 해제하면 polling 에 reset_id 가 온다 → /robo_shot/robot/reset
      (동작 노드) → 성공하면 /robo_shot/fueling/reset (주유 순서 노드) → 둘 다 성공해야 서버에 보고
      (PUT /robot/stop/{id}/reset). 순서 노드 reset 이 실패하면 다음 polling 에서 그것만 다시 부른다.
      보고가 실패하면 다음 polling 에서 보고만 다시 한다.
      reset 응답은 지금 진행 중인 호출(토큰)의 것만 반영한다: 시간 초과로 버린 호출의 늦은 성공으로
      순서 노드 reset 을 부르면, 관리자가 보지 못한 새 고장까지 풀 수 있다.
      reset 할 일은 서버에 남으므로, 브리지가 재시작돼 이 객체가 새로 만들어져도 이어서 한다.
      (브리지 기억만으로 reset 하지 않는다: 손으로 부른 정지를 멋대로 풀거나, 동작 중 순서 상태를 지우지 않게)
    - 정지 결과 보고(PUT /robot/stop/{id}/ack)가 실패하면 결과를 보관했다가 다음 polling 에 보고만 다시 한다
      (로봇 정지 서비스는 다시 부르지 않음). 서버가 그 정지를 더 이상 요구하지 않거나(해제·다른 정지),
      서버가 409·404 로 답하면 보관한 결과를 버린다.
    - 서비스 호출은 한 번에 하나. 응답이 call_timeout_s 안에 없으면 expire() 가 그 호출을 끝낸다
      (정지는 실패로 보고·재시도, reset 은 다음 polling 에 다시). 늦게 온 응답은 토큰으로 구분해
      새 호출의 진행 표시를 건드리지 않는다. 늦게라도 '멈춤 성공'이 오면 그것은 반영한다 (실제로 멈췄으므로).
    """

    def __init__(self, retry_s: float = 3.0, call_timeout_s: float = 5.0) -> None:
        self.retry_s = retry_s
        self.call_timeout_s = call_timeout_s
        self.confirmed_id: int | None = None  # 로봇이 멈췄다고 답한 stop_id
        self.robot_stopped = False  # 이번 실행에서 정지를 보냄 (해제 전까지 새 주유 안 함)
        self.motion_reset_id: int | None = None  # 동작 노드 reset 은 됐고 순서 노드 reset 이 남은 stop_id
        self.reset_done_id: int | None = None  # 두 노드 reset 을 마쳤지만 서버 보고가 아직일 수 있는 stop_id
        self._last_fail_at: float | None = None
        self._last_fail_id: int | None = None
        self._seq = 0
        self._token: int | None = None  # 진행 중인 호출
        self._kind: str | None = None  # 'stop' | 'reset'
        self._call_id: int | None = None
        self._since = 0.0
        self.pending_ack: tuple[int, bool, str] | None = None  # 서버에 아직 못 보낸 정지 결과 (stop_id, stopped, message)

    @property
    def in_flight(self) -> bool:
        return self._token is not None

    @property
    def holding(self) -> bool:
        """정지 상태: 새 주유를 시작하지 않는다."""
        return self.robot_stopped or self.in_flight

    def next_call(self, stop: bool, stop_id: int | None, reset_id: int | None, now: float) -> str | None:
        """이번 polling 에서 할 일: 'stop' | 'reset' | 'reset_ack' | None. (먼저 expire(now) 를 부를 것)"""
        if self.in_flight:
            return None
        if self.pending_ack is not None:
            ack_id, _, _ = self.pending_ack
            if not stop or stop_id != ack_id:
                self.pending_ack = None  # 서버가 그 정지를 더 이상 요구하지 않음 (해제됐거나 새 정지)
            else:
                return "stop_ack"  # 결과 보고만 다시
        if stop:
            if stop_id is None or stop_id == self.confirmed_id:
                return None
            if not self._retry_due(stop_id, now):
                return None
            return "stop"
        if reset_id is not None:
            # 이미 reset 했는데 서버가 아직 모르면 보고만 다시 (reset 을 두 번 하지 않음)
            if reset_id == self.reset_done_id:
                return "reset_ack"
            if reset_id == self.motion_reset_id:
                return "fueling_reset"  # 동작 노드는 풀림, 순서 노드만 다시
            return "reset"
        return None

    def on_call_sent(self, kind: str, call_id: int, now: float) -> int:
        """서비스 호출 시작. 응답 콜백에 넘길 토큰을 돌려준다."""
        self._seq += 1
        self._token, self._kind, self._call_id, self._since = self._seq, kind, call_id, now
        return self._seq

    def expire(self, now: float) -> tuple[str, int] | None:
        """응답이 call_timeout_s 를 넘긴 호출을 끝낸다. 끝낸 호출이 있으면 (kind, id)."""
        if not self.in_flight or now - self._since < self.call_timeout_s:
            return None
        kind, call_id = self._kind, self._call_id
        self._clear()
        if kind == "stop":
            self._record_stop_failure(call_id, now)
        return kind, call_id

    def on_stop_result(self, token: int, stop_id: int, success: bool, now: float) -> None:
        if token == self._token:
            self._clear()
        elif not success:
            return  # 이미 시간 초과로 실패 처리한 늦은 응답
        if success:
            self.robot_stopped = True
            self.confirmed_id = stop_id
            self._last_fail_id = self._last_fail_at = None
        else:
            self._record_stop_failure(stop_id, now)

    def on_reset_result(self, token: int, reset_id: int, success: bool) -> bool:
        """동작 노드 reset 응답. 순서 노드 reset 을 이어서 불러야 하면 True.

        시간 초과로 버린 호출의 늦은 응답은 무시한다 (False): 다음 polling 에 reset 을 다시 부른다.
        """
        if token != self._token:
            return False
        self._clear()
        if success:
            self.motion_reset_id = reset_id
        return success

    def on_fueling_reset_result(self, token: int, reset_id: int, success: bool) -> bool:
        """순서 노드 reset 응답. 두 노드 모두 풀려 서버에 보고해야 하면 True."""
        if token != self._token:
            return False
        self._clear()
        if not success:
            return False  # motion_reset_id 는 그대로: 다음 polling 에 순서 노드만 다시
        self.robot_stopped = False
        self.motion_reset_id = None
        self.reset_done_id = reset_id
        return True

    def keep_ack(self, stop_id: int, stopped: bool, message: str) -> None:
        """보고할 정지 결과를 보관 (보고에 성공하면 ack_done)."""
        self.pending_ack = (stop_id, stopped, message)

    def ack_done(self, stop_id: int) -> None:
        """보고 성공, 또는 서버가 409·404 로 더 받지 않음 → 보관한 결과를 버린다."""
        if self.pending_ack is not None and self.pending_ack[0] == stop_id:
            self.pending_ack = None

    def _retry_due(self, stop_id: int, now: float) -> bool:
        return not (self._last_fail_id == stop_id and self._last_fail_at is not None and now - self._last_fail_at < self.retry_s)

    def _record_stop_failure(self, stop_id: int, now: float) -> None:
        self.robot_stopped = True  # 정지를 보냈으므로 해제 전까지 새 주유 안 함
        self._last_fail_id, self._last_fail_at = stop_id, now

    def _clear(self) -> None:
        self._token = self._kind = self._call_id = None
