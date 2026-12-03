"""Fueling 액션 서버 (주유 순서 노드): 주유 1건을 받아 11단계 동작 액션을 차례로 부른다.

  server_bridge ──Fueling──▶ [이 노드] ──CoverOpen → CapOpen → … → GoHome──▶ fuel_motion_server

- 단계가 바뀔 때마다 Fueling 피드백(step, step_index, step_count)을 보낸다.
- 6단계(모의 주유)에서는 금액·리터가 올라가는 피드백을 그대로 전달한다.
- 한 단계라도 실패하면 그 자리에서 멈추고 failed_step / error_code 로 결과를 보낸다.
  노즐·캡을 든 채 자동으로 되돌리지 않는다 (관리자 확인).
- 한 번에 1건만. 주유 중에 온 goal은 거절한다.
- /robo_shot/robot/state (RobotState) 를 state_period 마다 발행한다.

파라미터
  action_name         (기본 fueling)
  default_unit_price  goal.unit_price 가 0일 때 쓸 모의 단가 원/L (기본 1700.0)
  wait_server_s       동작 액션 서버를 기다리는 시간 (기본 5.0)
  state_period        상태 발행 주기 초 (기본 0.5)
"""

import threading
import time

import rclpy
from action_msgs.msg import GoalStatus
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

from robo_shot_interfaces import action as actions
from robo_shot_interfaces.action import Fueling
from robo_shot_interfaces.msg import RobotState
from std_srvs.srv import Trigger

from robo_shot_bridge.motion_steps import STEP_COUNT, STEPS, Step

# 이 상태에서는 새 주유를 받지 않는다 (reset 전까지)
BLOCKED_MODES = (RobotState.MODE_FAULT, RobotState.MODE_STOPPED)


def _mode_name(mode: int) -> str:
    return {
        RobotState.MODE_IDLE: "대기",
        RobotState.MODE_RUNNING: "주유 중",
        RobotState.MODE_FAULT: "고장",
        RobotState.MODE_STOPPED: "정지",
    }.get(mode, str(mode))

FUEL_TYPES = ("휘발유", "경유")


class StepFailed(Exception):
    def __init__(self, code: str, message: str, partial=None):
        super().__init__(message)
        self.code = code
        self.partial = partial  # 실패한 동작의 결과 (모의 주유면 정지 시점까지의 금액·리터)


class FuelingSequencer(Node):
    def __init__(self) -> None:
        super().__init__("fueling_action_server")
        self.declare_parameter("action_name", "fueling")
        self.declare_parameter("default_unit_price", 1700.0)
        self.declare_parameter("wait_server_s", 5.0)
        self.declare_parameter("state_period", 0.5)
        self._default_price = float(self.get_parameter("default_unit_price").value)
        self._wait_server_s = float(self.get_parameter("wait_server_s").value)

        group = ReentrantCallbackGroup()
        self._motion_clients = {
            s.key: ActionClient(self, getattr(actions, s.action), s.ros_name, callback_group=group) for s in STEPS
        }
        self._busy = threading.Lock()
        self._state = RobotState()
        self._state_pub = self.create_publisher(RobotState, "/robo_shot/robot/state", 10)
        self.create_timer(float(self.get_parameter("state_period").value), self._publish_state, callback_group=group)

        # 관리자 해제 때 브리지가 /robo_shot/robot/reset(동작 노드) 다음에 부른다 → 고장·정지 상태를 푼다
        self.create_service(Trigger, "/robo_shot/fueling/reset", self._on_reset, callback_group=group)

        self._server = ActionServer(
            self, Fueling, self.get_parameter("action_name").value,
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=lambda _: CancelResponse.ACCEPT,
            callback_group=group,
        )
        self.get_logger().info(f"Fueling 순서 노드 준비 ({STEP_COUNT}단계)")

    # --- goal 접수 ---

    def _on_goal(self, goal: Fueling.Goal) -> GoalResponse:
        if self._busy.locked():
            self.get_logger().warn(f"주유 중이라 {goal.car_num} 요청을 거절합니다.")
            return GoalResponse.REJECT
        if self._state.mode in BLOCKED_MODES:
            # 고장·정지 뒤에는 팔 자세·그리퍼 상태를 믿을 수 없다: 관리자 해제(reset) 전까지 새 주유를 받지 않는다
            self.get_logger().error(
                f"{_mode_name(self._state.mode)} 상태라 {goal.car_num} 요청을 거절합니다. "
                "관리자 확인 후 해제하세요 (/robo_shot/fueling/reset)."
            )
            return GoalResponse.REJECT
        if goal.line_num not in (1, 2) or goal.fuel_type not in FUEL_TYPES or goal.amount <= 0:
            self.get_logger().error(f"잘못된 주유 요청을 거절합니다: {goal}")
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def _on_reset(self, _req, res):
        if self._busy.locked():
            res.success, res.message = False, "주유가 아직 끝나지 않았습니다."
            return res
        previous = _mode_name(self._state.mode)
        self._set_state(RobotState.MODE_IDLE, car_num="", step_index=0, step="", error_code="")
        res.success, res.message = True, f"{previous} → 대기 (새 주유 가능)"
        self.get_logger().info(f"주유 순서 노드 해제: {res.message}")
        return res

    # --- 실행 ---

    def _execute(self, goal_handle) -> Fueling.Result:
        goal = goal_handle.request
        result = Fueling.Result()
        if not self._busy.acquire(blocking=False):
            goal_handle.abort()
            result.success, result.error_code, result.message = False, "BUSY", "busy"
            return result

        price = goal.unit_price if goal.unit_price > 0 else self._default_price
        feedback = Fueling.Feedback()
        feedback.step_count = STEP_COUNT
        self._set_state(RobotState.MODE_RUNNING, car_num=goal.car_num, error_code="")
        self.get_logger().info(f"주유 시작: {goal.car_num} {goal.line_num}번 라인 {goal.fuel_type} {goal.amount}원 ({price}원/L)")
        try:
            for step in STEPS:
                if goal_handle.is_cancel_requested:
                    raise StepFailed("CANCELED", f"'{step.name}' 전에 취소")
                feedback.step, feedback.step_index = step.name, step.index
                goal_handle.publish_feedback(feedback)
                self._set_state(step_index=step.index, step=step.name)

                def on_feedback(msg, step=step):
                    if step.key == "dispense":
                        feedback.dispensed_amount = msg.feedback.dispensed_amount
                        feedback.dispensed_liters = msg.feedback.dispensed_liters
                        goal_handle.publish_feedback(feedback)

                res = self._call(step, self._goal_for(step, goal, price), on_feedback, goal_handle)
                if hasattr(res, "holding"):
                    self._state.holding = res.holding
                if step.key == "dispense":
                    result.dispensed_amount, result.dispensed_liters = res.dispensed_amount, res.dispensed_liters
                elif step.key == "pump_place":
                    result.nozzle_returned = True
                elif step.key == "cover_close":
                    result.port_closed = True
                elif step.key == "go_home":
                    result.arm_home = True
        except StepFailed as e:
            current = feedback.step_index
            result.success, result.failed_step, result.error_code = False, current, e.code
            # 정지·취소돼도 그때까지 주유한 양은 남긴다. 셋 다 누적값이라 최댓값이 실제 주유량이다:
            # result = 6단계가 끝나며 확정된 값 (늦게 도착한 피드백이 이보다 작을 수 있다)
            # feedback = 마지막 피드백, partial = 실패한 동작이 돌려준 정지 시점 값
            partial = e.partial
            result.dispensed_amount = max(
                int(result.dispensed_amount),
                int(feedback.dispensed_amount),
                int(getattr(partial, "dispensed_amount", 0) or 0),
            )
            result.dispensed_liters = max(
                float(result.dispensed_liters),
                float(feedback.dispensed_liters),
                float(getattr(partial, "dispensed_liters", 0.0) or 0.0),
            )
            result.message = f"{current}단계 {feedback.step}: {e}"
            if e.code == "CANCELED" and goal_handle.is_cancel_requested:
                goal_handle.canceled()
            else:
                goal_handle.abort()
            mode = RobotState.MODE_STOPPED if e.code == "STOPPED" else RobotState.MODE_FAULT
            self._set_state(mode, error_code=e.code)
            self.get_logger().error(f"주유 실패: {goal.car_num} {result.message} [{e.code}]")
            return result
        finally:
            self._busy.release()

        goal_handle.succeed()
        result.success, result.message = True, "fueling completed"
        self._set_state(RobotState.MODE_IDLE, car_num="", step_index=0, step="", error_code="")
        self.get_logger().info(f"주유 완료: {goal.car_num} {result.dispensed_amount}원 {result.dispensed_liters}L")
        return result

    def _goal_for(self, step: Step, goal: Fueling.Goal, price: float):
        msg = getattr(actions, step.action).Goal()
        if step.key == "dispense":
            msg.fuel_type, msg.amount, msg.unit_price = goal.fuel_type, goal.amount, float(price)
            return msg
        if step.uses_line:
            msg.line_num = goal.line_num
        if step.uses_fuel:
            msg.fuel_type = goal.fuel_type
        return msg

    def _call(self, step: Step, goal_msg, on_feedback, parent):
        """동작 액션 1개를 보내고 끝날 때까지 기다린다. 실패면 StepFailed."""
        client = self._motion_clients[step.key]
        if not client.wait_for_server(timeout_sec=self._wait_server_s):
            raise StepFailed("MOTION_SERVER_UNAVAILABLE", f"{step.ros_name} 액션 서버가 없습니다.")

        handle = self._wait(client.send_goal_async(goal_msg, feedback_callback=on_feedback))
        if handle is None or not handle.accepted:
            raise StepFailed("REJECTED", f"{step.name} 요청이 거절되었습니다 (다른 동작 중).")

        result_future = handle.get_result_async()
        while not result_future.done():
            if parent.is_cancel_requested:
                handle.cancel_goal_async()
            time.sleep(0.05)
        wrapped = result_future.result()
        res = wrapped.result
        if wrapped.status != GoalStatus.STATUS_SUCCEEDED or not res.success:
            raise StepFailed(res.error_code or f"STATUS_{wrapped.status}", res.message or "동작 실패", partial=res)
        return res

    @staticmethod
    def _wait(future, timeout: float = 10.0):
        end = time.monotonic() + timeout
        while not future.done() and time.monotonic() < end:
            time.sleep(0.02)
        return future.result() if future.done() else None

    # --- 상태 ---

    def _set_state(self, mode: int | None = None, **fields) -> None:
        if mode is not None:
            self._state.mode = mode
        for k, v in fields.items():
            setattr(self._state, k, v)

    def _publish_state(self) -> None:
        self._state.stamp = self.get_clock().now().to_msg()
        self._state_pub.publish(self._state)


def main(args=None) -> None:
    rclpy.init(args=args)
    node = FuelingSequencer()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
