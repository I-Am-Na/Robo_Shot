"""중간 연결 노드: 서버 polling → Fueling 액션 전송 → 완료 보고.

흐름
  1. poll_interval마다 GET /robot/task
  2. start=true 이고 지금 주유 중이 아니면 Fueling 액션 goal 전송 (같은 차량은 한 번만)
  3. 결과 success=true → PUT /car/{car_num}/complete (실패하면 다음 polling 때 다시 보고)
     결과 실패 → 그 차량은 자동으로 다시 시작하지 않음 (로그 확인 필요)
  4. 실행 기록(robot_action): goal 전송 시 POST /robot/actions, 수락·단계·결과 때 PUT /robot/actions/{id}
     기록 실패는 로그만 남기고 주유는 계속한다.
     모의 주유(6단계) 금액·리터는 0.3초에 한 번만 서버에 보낸다 (단계가 바뀌면 바로).
  5. 화면 긴급 정지: 주유 중에도 매 polling 마다 GET /robot/task 를 확인한다.
     stop=true → /robo_shot/robot/stop (std_srvs/Trigger) 호출 → PUT /robot/stop/{stop_id}/ack 로 응답 그대로 보고
     (멈춤은 로봇 응답 success=true 로만 확인. 주유 중이던 Fueling 은 STOPPED 로 실패 처리된다)
     관리자가 해제하면 reset_id 가 옴 → /robo_shot/robot/reset → PUT /robot/stop/{reset_id}/reset
     (거절되면 다음 polling 에서 다시. 할 일이 서버에 남아 브리지가 재시작돼도 이어서 한다)

파라미터
  server_url     (string, 기본 http://localhost:8000)
  poll_interval  (double, 초, 기본 조회 주기 0.5. 통신 및 콜백 지연에 따라 정지 전달은 더 오래 걸릴 수 있다)
  action_name    (string, 기본 fueling)
"""

import rclpy
from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient
from rclpy.node import Node
from std_srvs.srv import Trigger

import time

from robo_shot_bridge.dispatcher import Dispatcher, StopControl, result_amounts
from robo_shot_bridge.server_client import RobotTask, ServerClient, ServerError
from robo_shot_interfaces.action import Fueling
from robo_shot_interfaces.msg import RobotState

FEEDBACK_MIN_INTERVAL = 0.3
STEP_COUNT_DONE = Fueling.Goal.STEP_COUNT if hasattr(Fueling.Goal, "STEP_COUNT") else 11


class ServerBridgeNode(Node):
    def __init__(self) -> None:
        super().__init__("server_bridge")
        self.declare_parameter("server_url", "http://localhost:8000")
        self.declare_parameter("poll_interval", 0.5)
        self.declare_parameter("action_name", "fueling")

        server_url = self.get_parameter("server_url").value
        poll_interval = float(self.get_parameter("poll_interval").value)
        action_name = self.get_parameter("action_name").value

        self._server = ServerClient(server_url)
        self._dispatcher = Dispatcher()
        self._action_ids: dict[str, int] = {}  # car_num -> robot_action id (진행 중인 기록)
        self._last_fb: tuple[int, float] = (0, 0.0)  # (step_index, 마지막으로 서버에 보낸 시각)
        self._action = ActionClient(self, Fueling, action_name)
        self._stop = StopControl()
        self._stop_srv = self.create_client(Trigger, "/robo_shot/robot/stop")
        self._reset_srv = self.create_client(Trigger, "/robo_shot/robot/reset")
        self._fueling_reset_srv = self.create_client(Trigger, "/robo_shot/fueling/reset")
        self.create_subscription(RobotState, "/robo_shot/robot/state", self._on_robot_state, 10)
        self._timer = self.create_timer(poll_interval, self._poll)
        self.get_logger().info(f"polling {server_url}/robot/task every {poll_interval}s, action='{action_name}'")

    # --- polling ---

    def _poll(self) -> None:
        # 주유 중에도 매번 묻는다: 긴급 정지를 놓치지 않기 위해
        try:
            task = self._server.get_task()
        except ServerError as e:
            self.get_logger().warn(str(e), throttle_duration_sec=10.0)
            task = None
        self._expire_call()
        if task is not None:
            self._handle_stop(task)
        if self._dispatcher.pending_rejects:
            self._send_pending_rejects()

        if self._dispatcher.pending_complete:
            self._report_complete(self._dispatcher.pending_complete)
            return
        if task is None or self._dispatcher.busy or self._stop.holding or task.stop:
            return

        if task.start and self._dispatcher.robot_blocked:
            self.get_logger().error(
                "로봇이 고장·정지 상태라 새 주유를 보내지 않습니다. 관리자 화면에서 긴급 정지 → 해제로 초기화하세요.",
                throttle_duration_sec=30.0,
            )
        if task.start and task.car_num in self._dispatcher.failed_cars:
            self.get_logger().error(
                f"{task.car_num} 은(는) 주유에 실패한 차량이라 자동으로 다시 시작하지 않습니다.",
                throttle_duration_sec=30.0,
            )
        goal = self._dispatcher.next_goal(task)
        if goal is None:
            return

        if not self._action.server_is_ready():
            self.get_logger().warn("Fueling 액션 서버가 아직 없습니다. 다음 polling에서 다시 시도합니다.",
                                   throttle_duration_sec=10.0)
            return
        self._send_goal(goal)

    # --- 긴급 정지 ---

    def _expire_call(self) -> None:
        now = time.monotonic()
        expired = self._stop.expire(now)
        if expired is not None:
            kind, call_id = expired
            if kind == "stop":
                msg = f"로봇 정지 서비스가 {self._stop.call_timeout_s:.0f}초 안에 응답하지 않았습니다. 현장 비상 정지 장치를 사용하세요."
                self.get_logger().error(f"정지 #{call_id}: {msg}")
                self._ack_stop(call_id, False, msg)
            else:
                self.get_logger().warn(f"reset #{call_id}: 응답 없음, 다시 시도합니다.")
                try:
                    self._server.report_reset_timeout(call_id)
                except ServerError as e:
                    self.get_logger().warn(f"reset #{call_id} 시간 초과 보고 실패: {e}")

    def _handle_stop(self, task: RobotTask) -> None:
        call = self._stop.next_call(task.stop, task.stop_id, task.reset_id, time.monotonic())
        if call == "stop":
            self._call_stop(int(task.stop_id))
        elif call == "reset":
            self._call_reset(int(task.reset_id))
        elif call == "fueling_reset":
            self._call_fueling_reset(int(task.reset_id))
        elif call == "reset_ack":
            self._ack_reset(int(task.reset_id))
        elif call == "stop_ack":
            self._send_pending_ack()

    def _call_stop(self, stop_id: int) -> None:
        self.get_logger().error(f"화면 긴급 정지 요청 #{stop_id}: 로봇에 정지를 보냅니다.")
        if not self._stop_srv.service_is_ready():
            msg = "로봇 정지 서비스(/robo_shot/robot/stop)가 없습니다. 현장 비상 정지 장치를 사용하세요."
            self.get_logger().error(msg)
            token = self._stop.on_call_sent("stop", stop_id, time.monotonic())
            self._stop.on_stop_result(token, stop_id, False, time.monotonic())
            self._ack_stop(stop_id, False, msg)
            return
        token = self._stop.on_call_sent("stop", stop_id, time.monotonic())
        future = self._stop_srv.call_async(Trigger.Request())
        future.add_done_callback(lambda f: self._on_stop_response(token, stop_id, f))

    def _on_stop_response(self, token: int, stop_id: int, future) -> None:
        try:
            res = future.result()
            ok, msg = bool(res.success), res.message
        except Exception as e:  # noqa: BLE001 - 서비스 호출 실패도 결과로 보고한다
            ok, msg = False, f"정지 서비스 호출 실패: {e}"
        self._stop.on_stop_result(token, stop_id, ok, time.monotonic())
        (self.get_logger().warn if ok else self.get_logger().error)(f"정지 응답 #{stop_id}: success={ok} {msg}")
        self._ack_stop(stop_id, ok, msg)

    def _ack_stop(self, stop_id: int, ok: bool, msg: str) -> None:
        self._stop.keep_ack(stop_id, ok, msg)  # 보고가 실패해도 결과를 잃지 않게 먼저 보관
        self._send_pending_ack()

    def _send_pending_ack(self) -> None:
        pending = self._stop.pending_ack
        if pending is None:
            return
        stop_id, ok, msg = pending
        try:
            self._server.ack_stop(stop_id, ok, msg)
        except ServerError as e:
            if e.status in (404, 409):
                # 이미 해제됐거나 없는 정지: 더 보고할 필요 없음 (로봇은 정지 상태 그대로, reset 은 서버가 시킬 때)
                self.get_logger().warn(f"정지 #{stop_id} 결과 보고 중단 (서버 {e.status}): {e}")
                self._stop.ack_done(stop_id)
            else:
                self.get_logger().warn(f"정지 #{stop_id} 결과 보고 실패, 다음 polling 에서 다시 보고합니다: {e}",
                                       throttle_duration_sec=5.0)
            return
        self._stop.ack_done(stop_id)

    def _call_reset(self, reset_id: int) -> None:
        if not self._reset_srv.service_is_ready():
            self.get_logger().warn("정지 해제: /robo_shot/robot/reset 서비스가 없습니다. 다시 시도합니다.",
                                   throttle_duration_sec=10.0)
            return
        token = self._stop.on_call_sent("reset", reset_id, time.monotonic())
        future = self._reset_srv.call_async(Trigger.Request())
        future.add_done_callback(lambda f: self._on_reset_response(token, reset_id, f))

    def _on_reset_response(self, token: int, reset_id: int, future) -> None:
        try:
            res = future.result()
            ok, msg = bool(res.success), res.message
        except Exception as e:  # noqa: BLE001
            ok, msg = False, str(e)
        if self._stop.on_reset_result(token, reset_id, ok):
            self.get_logger().info(f"관리자 해제 #{reset_id} → 동작 노드 해제: {msg}")
            self._call_fueling_reset(reset_id)  # 순서 노드까지 풀려야 해제 완료
        elif ok:
            self.get_logger().warn(f"해제 #{reset_id}: 시간 초과로 버린 reset 의 늦은 응답이라 무시합니다.")
        else:
            self.get_logger().warn(f"로봇 정지 해제 거절 (다음 polling 에서 다시): {msg}", throttle_duration_sec=5.0)

    def _call_fueling_reset(self, reset_id: int) -> None:
        """주유 순서 노드의 고장·정지 상태를 푼다. 성공해야 서버에 해제를 보고한다."""
        if not self._fueling_reset_srv.service_is_ready():
            self.get_logger().warn("정지 해제: /robo_shot/fueling/reset 서비스가 없습니다. 다음 polling 에서 다시 시도합니다.",
                                   throttle_duration_sec=10.0)
            return
        token = self._stop.on_call_sent("fueling_reset", reset_id, time.monotonic())
        future = self._fueling_reset_srv.call_async(Trigger.Request())
        future.add_done_callback(lambda f: self._on_fueling_reset_response(token, reset_id, f))

    def _on_fueling_reset_response(self, token: int, reset_id: int, future) -> None:
        try:
            res = future.result()
            ok, msg = bool(res.success), res.message
        except Exception as e:  # noqa: BLE001
            ok, msg = False, str(e)
        if self._stop.on_fueling_reset_result(token, reset_id, ok):
            self.get_logger().info(f"관리자 해제 #{reset_id} → 주유 순서 노드 해제: {msg}")
            self._ack_reset(reset_id)
        else:
            self.get_logger().warn(f"주유 순서 노드 해제 실패 (다음 polling 에서 다시): success={ok} {msg}",
                                   throttle_duration_sec=5.0)

    def _on_robot_state(self, msg: RobotState) -> None:
        blocked = msg.mode in (RobotState.MODE_FAULT, RobotState.MODE_STOPPED)
        if blocked != self._dispatcher.robot_blocked:
            (self.get_logger().error if blocked else self.get_logger().info)(
                f"로봇 상태: {'고장·정지 → 새 주유 중단' if blocked else '대기 → 새 주유 가능'} (error_code={msg.error_code})"
            )
        self._dispatcher.robot_blocked = blocked

    def _ack_reset(self, reset_id: int) -> None:
        try:
            self._server.ack_reset(reset_id)
            self.get_logger().info(f"서버에 reset 보고 #{reset_id} → 주유 다시 가능")
        except ServerError as e:
            self.get_logger().warn(f"reset 보고 실패, 다음 polling 에서 다시 보고합니다: {e}", throttle_duration_sec=10.0)

    # --- 액션 ---

    def _send_goal(self, task: RobotTask) -> None:
        msg = Fueling.Goal()
        msg.car_num = task.car_num
        msg.line_num = int(task.line_num)
        msg.fuel_type = task.fuel_type
        msg.amount = int(task.amount)
        msg.unit_price = float(task.unit_price or 0.0)  # 0이면 로봇 쪽 기본 단가

        car_num = task.car_num
        self._dispatcher.on_goal_sent(car_num)
        self._record_start(task)
        self.get_logger().info(f"주유 시작 요청: {car_num} {task.line_num}번 라인 {task.fuel_type} {task.amount}원")
        future = self._action.send_goal_async(msg, feedback_callback=self._on_feedback)
        future.add_done_callback(lambda f: self._on_goal_response(car_num, f))

    def _on_goal_response(self, car_num: str, future) -> None:
        handle = future.result()
        if not handle.accepted:
            self.get_logger().warn(f"로봇이 {car_num} 주유 요청을 거절했습니다. 다음 polling에서 다시 시도합니다.")
            self._dispatcher.on_goal_rejected(car_num)
            action_id = self._action_ids.pop(car_num, None)
            if action_id is not None:
                # 서버는 requested 기록이 남은 차량을 다시 내주지 않는다: rejected 가 저장될 때까지 다시 보낸다
                self._dispatcher.keep_reject(car_num, action_id)
                self._send_pending_rejects()
            return
        self._record(car_num, "running")
        handle.get_result_async().add_done_callback(lambda f: self._on_result(car_num, f))

    def _on_feedback(self, feedback_msg) -> None:
        fb = feedback_msg.feedback
        step_index = int(fb.step_index)
        last_index, last_at = self._last_fb
        now = time.monotonic()
        if step_index == last_index and now - last_at < FEEDBACK_MIN_INTERVAL:
            return  # 모의 주유 중 금액 갱신은 0.3초에 한 번만 (화면은 그 사이를 속도 추정으로 채운다)
        self._last_fb = (step_index, now)
        if step_index != last_index:
            self.get_logger().info(f"  [{step_index}/{fb.step_count}] {fb.step}")
        car_num = self._dispatcher.active_car
        if car_num:
            self._record(car_num, "running", step=fb.step, step_index=step_index,
                         step_count=int(fb.step_count), dispensed_amount=int(fb.dispensed_amount),
                         dispensed_liters=round(float(fb.dispensed_liters), 2))

    def _on_result(self, car_num: str, future) -> None:
        wrapped = future.result()
        res = wrapped.result
        self._last_fb = (0, 0.0)
        success = wrapped.status == GoalStatus.STATUS_SUCCEEDED and res.success
        self._dispatcher.on_fueling_finished(car_num, success)
        amounts = result_amounts(success, res.dispensed_amount, res.dispensed_liters)
        if success:
            self._record(car_num, "succeeded", finished=True, message=res.message or None,
                         step_index=STEP_COUNT_DONE, step_count=STEP_COUNT_DONE, **amounts)
        else:
            detail = f"[{res.error_code}] {res.message}" if res.error_code else (res.message or f"status={wrapped.status}")
            status = "canceled" if wrapped.status == GoalStatus.STATUS_CANCELED else "failed"
            self._record(car_num, status, finished=True, message=detail[:255],
                         step_index=int(res.failed_step) or None, **amounts)
        if success:
            self.get_logger().info(f"주유 완료: {car_num}")
            self._report_complete(car_num)
        else:
            self.get_logger().error(
                f"주유 실패: {car_num} (status={wrapped.status}, message={wrapped.result.message}). "
                "서버에는 완료 보고하지 않습니다."
            )

    # --- 실행 기록 (best-effort) ---

    def _record_start(self, task: RobotTask) -> None:
        try:
            self._action_ids[task.car_num] = self._server.create_action(task)
        except ServerError as e:
            self.get_logger().warn(f"실행 기록 생성 실패 (주유는 계속): {e}")

    def _record(self, car_num: str, status: str, finished: bool = False, **fields) -> None:
        action_id = self._action_ids.get(car_num)
        if action_id is None:
            return
        try:
            self._server.update_action(action_id, status, **fields)
        except ServerError as e:
            self.get_logger().warn(f"실행 기록 갱신 실패 ({status}): {e}", throttle_duration_sec=5.0)
        if finished:
            self._action_ids.pop(car_num, None)

    def _send_pending_rejects(self) -> None:
        for car_num, action_id in list(self._dispatcher.pending_rejects.items()):
            try:
                self._server.update_action(action_id, "rejected", message="goal rejected by robot")
            except ServerError as e:
                if e.status in (404, 409):
                    # 기록이 없거나 이미 끝난 기록: 다시 보내도 같은 답
                    self.get_logger().warn(f"{car_num} 거절 기록 갱신 중단 (서버 {e.status}): {e}")
                    self._dispatcher.reject_saved(car_num)
                else:
                    self.get_logger().warn(f"{car_num} 거절 기록 갱신 실패, 다음 polling 에서 다시 보냅니다: {e}",
                                           throttle_duration_sec=5.0)
                continue
            self._dispatcher.reject_saved(car_num)

    # --- 완료 보고 ---

    def _report_complete(self, car_num: str) -> None:
        try:
            next_car = self._server.complete(car_num)
        except ServerError as e:
            if e.status in (404, 409):
                # 다시 보내도 같은 답: 보고 대기를 끝내야 다음 차를 받는다 (서버 대기열은 관리자가 확인)
                self.get_logger().error(f"완료 보고를 서버가 받지 않습니다 ({e.status}), 보고를 멈춥니다: {e}")
                self._dispatcher.on_complete_refused(car_num)
                return
            self.get_logger().warn(f"완료 보고 실패, 다시 시도합니다: {e}", throttle_duration_sec=10.0)
            return
        self._dispatcher.on_complete_reported(car_num)
        self.get_logger().info(f"서버에 완료 보고: {car_num} → 다음 차량: {next_car or '없음'}")


def main(args=None) -> None:
    rclpy.init(args=args)
    node = ServerBridgeNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
