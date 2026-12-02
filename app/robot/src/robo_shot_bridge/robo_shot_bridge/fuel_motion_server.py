"""로봇 동작 액션 서버: 주유 11단계를 단계마다 별도 액션으로 연다.

  /robo_shot/arm/cover_open   CoverOpen      /robo_shot/arm/pump_place  PumpPlace
  /robo_shot/arm/cap_open     CapOpen        /robo_shot/arm/cap_pick    CapPick
  /robo_shot/arm/cap_store    CapStore       /robo_shot/arm/cap_close   CapClose
  /robo_shot/arm/pump_pick    PumpPick       /robo_shot/arm/cover_close CoverClose
  /robo_shot/arm/pump_fuel    PumpFuel       /robo_shot/arm/go_home     GoHome
  /robo_shot/dispense         Dispense (모의 주유: 금액·리터를 올리며 보고)

  /robo_shot/robot/stop   std_srvs/Trigger  지금 동작 정지 (success=true 일 때만 '멈춤 확인')
  /robo_shot/robot/reset  std_srvs/Trigger  관리자가 정리한 뒤 정지 해제·상태 초기화

- 한 번에 동작 1개만. 다른 동작 중에 온 요청은 거절한다.
- 순서 검사(check_order): 그리퍼 상태·앞 단계가 맞지 않으면 움직이지 않고 WRONG_ORDER.
- 정지 후에는 reset 전까지 모든 동작을 STOPPED 로 끝낸다.

파라미터
  backend         sim | doosan        (기본 sim)
  motion_seconds  sim 동작 1개 시간    (기본 1.0)
  flow_lps        모의 주유 속도 L/s   (기본 2.0)
  check_order     순서 검사            (기본 true)
  home_joints     대기 자세 관절값 6개 (doosan)
  robot_id        두산 로봇 namespace  (기본 dsr01, doosan)
  robot_model     두산 로봇 모델       (기본 m0609, doosan)
  vision_model_dir  손목 AI 모델 폴더 (기본: app/wrist/models 자동 탐색, doosan cap_open)
  vision_preview    true 면 카메라+YOLO 검출 화면을 /robo_shot/cap_vision/preview 로 발행·창 표시 (기본 false)
"""

import threading
import time

import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from std_srvs.srv import Trigger

from robo_shot_interfaces import action as actions
from robo_shot_bridge.motion_backends import (
    MotionStopped,
    NotAutonomous,
    SimBackend,
    make_doosan_backend,
)
from robo_shot_bridge.motion_steps import STEPS, MotionState, OrderError, Step, dispense_at

FEEDBACK_PERIOD = 0.2


class FuelMotionServer(Node):
    def __init__(self) -> None:
        super().__init__("fuel_motion_server")
        self.declare_parameter("backend", "sim")
        self.declare_parameter("motion_seconds", 1.0)
        self.declare_parameter("flow_lps", 2.0)
        self.declare_parameter("check_order", True)
        self.declare_parameter("home_joints", [0.0])
        self.declare_parameter("robot_id", "dsr01")
        self.declare_parameter("robot_model", "m0609")
        self.declare_parameter("vision_model_dir", "")
        self.declare_parameter("vision_preview", False)

        backend = self.get_parameter("backend").value
        if backend == "doosan":
            home = [float(v) for v in self.get_parameter("home_joints").value]
            self._backend = make_doosan_backend(
                self, home if len(home) == 6 else [],
                robot_id=self.get_parameter("robot_id").value,
                robot_model=self.get_parameter("robot_model").value,
                vision_model_dir=self.get_parameter("vision_model_dir").value,
                vision_preview=bool(self.get_parameter("vision_preview").value),
            )
        else:
            self._backend = SimBackend(float(self.get_parameter("motion_seconds").value))
        self._flow_lps = float(self.get_parameter("flow_lps").value)
        self._check_order = bool(self.get_parameter("check_order").value)

        self.state = MotionState()
        self._busy = threading.Lock()
        self._stop = threading.Event()  # 정지 요청 (reset 전까지 유지)
        group = ReentrantCallbackGroup()

        self._servers = []
        for step in STEPS:
            action_type = getattr(actions, step.action)
            execute = self._make_dispense() if step.key == "dispense" else self._make_motion(step, action_type)
            self._servers.append(ActionServer(
                self, action_type, step.ros_name,
                execute_callback=execute,
                goal_callback=self._on_goal,
                cancel_callback=lambda _: CancelResponse.ACCEPT,
                callback_group=group,
            ))
        self.create_service(Trigger, "/robo_shot/robot/stop", self._on_stop, callback_group=group)
        self.create_service(Trigger, "/robo_shot/robot/reset", self._on_reset, callback_group=group)
        mode = "시뮬레이션" if self._backend.simulated else "두산 로봇"
        self.get_logger().info(f"동작 액션 서버 {len(STEPS)}개 준비 ({mode}, 순서 검사={self._check_order})")

    # --- 공통 ---

    def _on_goal(self, _goal) -> GoalResponse:
        if self._busy.locked():
            self.get_logger().warn("다른 동작 중이라 요청을 거절합니다.")
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def _begin(self, step: Step) -> tuple[str, str] | None:
        """시작 전 검사. 문제가 있으면 (error_code, message)."""
        if self._stop.is_set():
            return "STOPPED", "정지 상태입니다. 관리자 확인 후 /robo_shot/robot/reset 을 호출하세요."
        if self._check_order:
            try:
                self.state.check(step)
            except OrderError as e:
                return "WRONG_ORDER", str(e)
        return None

    def _make_motion(self, step: Step, action_type):
        def execute(goal_handle):
            goal = goal_handle.request
            result = action_type.Result()
            with self._busy:
                problem = self._begin(step)
                if problem:
                    return self._fail(goal_handle, result, *problem)

                feedback = action_type.Feedback()

                def report(phase: str, progress: float) -> None:
                    feedback.phase, feedback.progress = phase, float(progress)
                    goal_handle.publish_feedback(feedback)

                def should_stop() -> bool:
                    return self._stop.is_set() or goal_handle.is_cancel_requested

                self.get_logger().info(f"[{step.index}] {step.name} 시작")
                try:
                    self._backend.run(
                        step,
                        getattr(goal, "line_num", 0),
                        getattr(goal, "fuel_type", ""),
                        float(getattr(goal, "speed_scale", 0.0)),
                        report,
                        should_stop,
                    )
                except MotionStopped as e:
                    code = "CANCELED" if goal_handle.is_cancel_requested and not self._stop.is_set() else "STOPPED"
                    return self._fail(goal_handle, result, code, str(e), canceled=code == "CANCELED")
                except NotAutonomous as e:
                    return self._fail(goal_handle, result, "NOT_AUTONOMOUS", str(e))
                except NotImplementedError as e:
                    return self._fail(goal_handle, result, "NOT_CALIBRATED", str(e))
                except Exception as e:  # noqa: BLE001 - 로봇 오류는 결과로 돌려준다
                    return self._fail(goal_handle, result, "MOTION_FAILED", str(e))

                self.state.finish(step)
                goal_handle.succeed()
                result.success, result.message, result.holding = True, f"{step.name} 완료", self.state.holding
                self.get_logger().info(f"[{step.index}] {step.name} 완료")
                return result

        return execute

    def _make_dispense(self):
        step = next(s for s in STEPS if s.key == "dispense")

        def execute(goal_handle):
            goal = goal_handle.request
            result = actions.Dispense.Result()
            with self._busy:
                problem = self._begin(step)
                if problem:
                    return self._fail(goal_handle, result, *problem)
                if goal.amount <= 0 or goal.unit_price <= 0:
                    return self._fail(goal_handle, result, "BAD_REQUEST", "amount, unit_price 는 0보다 커야 합니다.")

                self.get_logger().info(f"[6] 모의 주유 시작: {goal.amount}원, {goal.unit_price}원/L, {self._flow_lps}L/s")
                feedback = actions.Dispense.Feedback()
                start = time.monotonic()
                while True:
                    amount, liters, done = dispense_at(time.monotonic() - start, self._flow_lps,
                                                       int(goal.amount), float(goal.unit_price))
                    feedback.dispensed_amount, feedback.dispensed_liters = amount, liters
                    goal_handle.publish_feedback(feedback)
                    result.dispensed_amount, result.dispensed_liters = amount, liters
                    if done:
                        break
                    if self._stop.is_set() or goal_handle.is_cancel_requested:
                        code = "STOPPED" if self._stop.is_set() else "CANCELED"
                        return self._fail(goal_handle, result, code, f"주유 중 정지 ({amount}원, {liters}L)",
                                          canceled=code == "CANCELED")
                    time.sleep(FEEDBACK_PERIOD)

                self.state.finish(step)
                goal_handle.succeed()
                result.success, result.message = True, "모의 주유 완료"
                self.get_logger().info(f"[6] 모의 주유 완료: {result.dispensed_amount}원 {result.dispensed_liters}L")
                return result

        return execute

    def _fail(self, goal_handle, result, code: str, message: str, canceled: bool = False):
        if canceled:
            goal_handle.canceled()
        else:
            goal_handle.abort()
        result.success, result.error_code, result.message = False, code, message
        if hasattr(result, "holding"):
            result.holding = self.state.holding
        self.get_logger().error(f"동작 실패 [{code}] {message}")
        return result

    # --- 정지 / 해제 ---

    def _on_stop(self, _req, res):
        self._stop.set()
        res.success, res.message = self._backend.stop()
        self.get_logger().warn(f"정지 요청: success={res.success} {res.message}")
        return res

    def _on_reset(self, _req, res):
        if self._busy.locked():
            res.success, res.message = False, "동작이 아직 끝나지 않았습니다."
            return res
        self._stop.clear()
        self._backend.reset()
        self.state.reset()
        res.success, res.message = True, "정지 해제, 상태 초기화 (빈손)"
        self.get_logger().info(res.message)
        return res


def main(args=None) -> None:
    rclpy.init(args=args)
    node = FuelMotionServer()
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
