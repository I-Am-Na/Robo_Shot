"""동작을 실제로 수행하는 쪽. fuel_motion_server 가 단계마다 run(step, ...)을 부른다.

- SimBackend   : 로봇 없이 시험. 단계마다 motion_seconds 만큼 기다린다.
- DoosanBackend: 로봇 담당자의 DoosanMotion(cover_open, cap_open, ...)을 그대로 부른다.

오류 규칙 (fuel_motion_server 가 error_code 로 바꾼다)
  NotImplementedError → NOT_CALIBRATED  (보정 좌표가 아직 없는 동작)
  MotionStopped       → STOPPED         (정지 요청으로 멈춤)
  RuntimeError 등     → MOTION_FAILED
"""

import time
from collections.abc import Callable

from robo_shot_bridge.motion_steps import Step


class MotionStopped(Exception):
    pass


class NotAutonomous(Exception):
    pass


# phase 보고: (세부 단계 이름, 진행률 0~1)
Report = Callable[[str, float], None]
# 멈춰야 하는지 (정지·취소 요청)
ShouldStop = Callable[[], bool]


class SimBackend:
    simulated = True

    def __init__(self, motion_seconds: float = 1.0):
        self.motion_seconds = motion_seconds

    def run(self, step: Step, line_num: int, fuel_type: str, speed_scale: float,
            report: Report, should_stop: ShouldStop) -> None:
        phases = ("접근", "동작", "후퇴")
        per = self.motion_seconds / len(phases)
        for i, phase in enumerate(phases):
            report(phase, i / len(phases))
            end = time.monotonic() + per
            while time.monotonic() < end:
                if should_stop():
                    raise MotionStopped(f"{step.name} 중 정지")
                time.sleep(0.05)
        report("완료", 1.0)

    def stop(self) -> tuple[bool, str]:
        return True, "시뮬레이션 동작 정지"


class DoosanBackend:
    """DoosanMotion 메서드 이름 = 단계 key (cover_open, cap_open, ...). go_home 은 home_joints 로 이동.

    두산 API 호출은 동작이 끝날 때까지 돌아오지 않으므로(movej/movel + mwait) 동작 도중 취소는
    stop()(move_stop)으로만 멈출 수 있다.
    """

    simulated = False

    def __init__(self, motion, home_joints: list[float], velocity: float = 30.0, acceleration: float = 30.0):
        self.motion = motion
        self.home_joints = home_joints
        self.velocity = velocity
        self.acceleration = acceleration

    def run(self, step: Step, line_num: int, fuel_type: str, speed_scale: float,
            report: Report, should_stop: ShouldStop) -> None:
        try:
            self.motion.require_autonomous_mode()
        except RuntimeError as e:
            raise NotAutonomous(str(e)) from e
        report("동작", 0.0)
        if step.key == "go_home":
            if not self.home_joints:
                raise NotImplementedError("home_joints 파라미터(대기 자세 관절값 6개)가 없습니다.")
            scale = speed_scale if speed_scale > 0 else 1.0
            self.motion.move_joints(self.home_joints, self.velocity * scale, self.acceleration * scale)
        else:
            # TODO(로봇 담당): line_num / fuel_type 별 보정 좌표가 생기면 메서드에 넘기도록 바꾼다.
            getattr(self.motion, step.key)()
        if should_stop():
            raise MotionStopped(f"{step.name} 중 정지")
        report("완료", 1.0)

    def stop(self) -> tuple[bool, str]:
        try:
            self.motion.stop_motion()
        except Exception as e:  # noqa: BLE001 - 정지 실패는 그대로 알린다
            return False, str(e)
        return True, "로봇 move_stop 응답 확인"


def make_doosan_backend(node, home_joints: list[float], robot_id: str = "dsr01",
                        robot_model: str = "m0609") -> DoosanBackend:
    """DoosanMotion(robot_motion.py)을 만들어 DoosanBackend 로 감싼다.

    robot_motion.robot_session()은 rclpy.init()/shutdown()을 직접 하므로 이 노드 안에서는 쓰지 않고
    같은 내용을 여기서 만든다.

    - DSR_ROBOT2 함수는 DR_init.__dsr__node 를 직접 spin 하므로, fuel_motion_server 의 executor 에
      넣지 않는 별도 노드(dsr_node)를 쓴다.
    - stop_motion()은 DoosanMotion.node 를 spin 한다. 동작(movel+mwait)이 dsr_node 를 spin 하는 중에도
      정지할 수 있도록 정지 전용 노드(stop_node)를 따로 넘긴다. (DoosanMotion.node 는 stop_motion 에서만 쓰인다)
    """
    import rclpy
    import DR_init

    dsr_node = rclpy.create_node("robo_shot_dsr", namespace=robot_id)
    stop_node = rclpy.create_node("robo_shot_dsr_stop", namespace=robot_id)
    DR_init.__dsr__id = robot_id
    DR_init.__dsr__model = robot_model
    DR_init.__dsr__node = dsr_node

    from DSR_ROBOT2 import (  # DR_init 설정 뒤에 import 해야 한다
        DR_BASE,
        DR_MV_MOD_REL,
        DR_TOOL,
        OFF,
        ON,
        ROBOT_MODE_AUTONOMOUS,
        ROBOT_MODE_MANUAL,
        amovec,
        amovel,
        check_motion,
        get_current_posj,
        get_current_posx,
        get_robot_mode,
        movec,
        movej,
        movel,
        mwait,
        set_digital_output,
        set_robot_mode,
        wait,
    )

    from robo_shot_bridge.robot_motion import DoosanMotion

    motion = DoosanMotion(
        get_current_posj, get_current_posx, movej, movel, movec, amovel, amovec, check_motion, mwait,
        set_digital_output, wait, ON, OFF, DR_BASE, DR_TOOL, set_robot_mode, ROBOT_MODE_MANUAL,
        ROBOT_MODE_AUTONOMOUS, DR_MV_MOD_REL, get_robot_mode, stop_node,
    )
    node.get_logger().info(f"두산 로봇 연결: {robot_id}/{robot_model}")
    return DoosanBackend(motion, home_joints)
