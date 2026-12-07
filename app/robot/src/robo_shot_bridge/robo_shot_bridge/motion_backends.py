"""동작을 실제로 수행하는 쪽. fuel_motion_server 가 단계마다 run(step, ...)을 부른다.

- SimBackend   : 로봇 없이 시험. 단계마다 motion_seconds 만큼 기다린다.
- DoosanBackend: 로봇 담당자의 DoosanMotion(cover_open, cap_open, ...)을 그대로 부른다.

오류 규칙 (fuel_motion_server 가 error_code 로 바꾼다)
  NotImplementedError → NOT_CALIBRATED  (보정 좌표가 아직 없는 동작)
  MotionStopped       → STOPPED         (정지 요청으로 멈춤)
  RuntimeError 등     → MOTION_FAILED
"""

import threading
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

    def reset(self) -> None:
        pass


class CommandGate:
    """이동 명령 발행과 정지를 같은 lock 으로 묶는다.

    issue(): lock 안에서 '정지됐는지 확인 → 명령 발행'을 한 번에 한다.
    stop() : lock 안에서 정지 표시를 한다. 이후 move_stop 을 보낸다.
    그래서 정지 표시 전에 발행된 명령은 이미 컨트롤러에 들어가 move_stop 으로 멈추고,
    표시 뒤의 명령은 발행되지 않는다 (확인과 발행 사이 틈이 없다).
    발행은 비동기(amove*)로 해서 lock 은 컨트롤러가 명령을 받을 때까지만 잡는다.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stopped = False
        self.should_stop: ShouldStop = lambda: False  # 지금 단계의 정지·취소 확인 (run 이 바꾼다)

    def issue(self, command, *args, **kwargs):
        with self._lock:
            if self._stopped or self.should_stop():
                raise MotionStopped("정지 요청이 있어 이동 명령을 보내지 않았습니다.")
            return command(*args, **kwargs)

    def stop(self) -> None:
        with self._lock:
            self._stopped = True

    def reset(self) -> None:
        with self._lock:
            self._stopped = False

    def wrap(self, command):
        return lambda *args, **kwargs: self.issue(command, *args, **kwargs)


class DoosanBackend:
    """DoosanMotion 메서드 이름 = 단계 key (cover_open, cap_open, ...). go_home 은 home_joints 로 이동.

    동작 메서드는 이동이 끝날 때까지 돌아오지 않으므로(amovej/amovel + wait_for_motion) 동작 도중 취소는
    stop()(move_stop)으로만 멈출 수 있다. motion 의 이동 함수는 gate 를 거쳐 발행된다 (CommandGate).
    """

    simulated = False

    def __init__(self, motion, home_joints: list[float], velocity: float = 30.0, acceleration: float = 30.0,
                 gate: CommandGate | None = None):
        self.motion = motion
        self.home_joints = home_joints
        self.velocity = velocity
        self.acceleration = acceleration
        self.gate = gate or CommandGate()

    def run(self, step: Step, line_num: int, fuel_type: str, speed_scale: float,
            report: Report, should_stop: ShouldStop) -> None:
        self.gate.should_stop = should_stop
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
            try:
                getattr(self.motion, step.key)()
            except (RuntimeError, TimeoutError) as e:
                # 정지 요청으로 멈춰서 생긴 실패(예: 접촉 전에 멈춤)는 STOPPED 로 알린다
                if should_stop():
                    raise MotionStopped(f"{step.name} 중 정지 ({e})") from e
                raise
        if should_stop():
            raise MotionStopped(f"{step.name} 중 정지")
        report("완료", 1.0)

    def stop(self) -> tuple[bool, str]:
        self.gate.stop()  # 이후 이동 명령은 발행되지 않는다. 이미 발행된 것은 아래 move_stop 으로 멈춘다
        try:
            self.motion.stop_motion()
        except Exception as e:  # noqa: BLE001 - 정지 실패는 그대로 알린다
            return False, str(e)
        return True, "로봇 move_stop 응답 확인"

    def reset(self) -> None:
        self.gate.reset()


def make_doosan_backend(node, home_joints: list[float], robot_id: str = "dsr01",
                        robot_model: str = "m0609", vision_model_dir: str = "",
                        vision_preview: bool = False) -> DoosanBackend:
    """DoosanMotion(robot_motion.py)을 만들어 DoosanBackend 로 감싼다.

    robot_motion.robot_session()은 rclpy.init()/shutdown()을 직접 하므로 이 노드 안에서는 쓰지 않고
    같은 내용을 여기서 만든다.

    - DSR_ROBOT2 함수는 DR_init.__dsr__node 를 직접 spin 하므로, fuel_motion_server 의 executor 에
      넣지 않는 별도 노드(dsr_node)를 쓴다.
    - stop_motion()은 DoosanMotion.node 를 spin 한다. 동작(amovel+wait_for_motion)이 dsr_node 를 spin 하는 중에도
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
        amovej,
        amovel,
        check_motion,
        get_current_posj,
        get_current_posx,
        get_robot_mode,
        mwait,
        set_digital_output,
        set_robot_mode,
        wait,
    )

    from robo_shot_bridge.robot_motion import DoosanMotion

    # 이동 명령은 모두 gate 를 거쳐 비동기로 발행한다. 비동기 발행 직후의 mwait() 는 이동이 시작되기 전이라
    # 바로 돌아오므로, 아래에서 mwait 자리를 wait_for_motion(시작 확인 → 정지까지 대기)으로 바꾼다.
    gate = CommandGate()
    motion = DoosanMotion(
        get_current_posj, get_current_posx,
        gate.wrap(amovej), gate.wrap(amovel), gate.wrap(amovec),  # movej, movel, movec 자리
        gate.wrap(amovel), gate.wrap(amovec),
        check_motion, mwait,
        set_digital_output, wait, ON, OFF, DR_BASE, DR_TOOL, set_robot_mode, ROBOT_MODE_MANUAL,
        ROBOT_MODE_AUTONOMOUS, DR_MV_MOD_REL, get_robot_mode, stop_node,
    )
    # mwait 만 쓰면 도착 전에 카메라 판정을 한다 (2026-12-04 커버 열기 'Closed cover not visible')
    motion._mwait = motion.wait_for_motion
    node.get_logger().info(f"두산 로봇 연결: {robot_id}/{robot_model}")

    # 캡 손잡이 비전 (cap_open). 모델은 첫 사용 때 불러온다. 만들지 못해도 다른 단계는 쓸 수 있다.
    try:
        from robo_shot_bridge.cap_vision import CapHandleVision

        motion.cap_vision = CapHandleVision(robot_id, vision_model_dir, preview=vision_preview)
    except Exception as e:  # noqa: BLE001 - 카메라 쪽 문제로 노드 전체가 죽지 않게
        node.get_logger().warn(f"캡 손잡이 비전을 켜지 못했습니다 (cap_open 불가): {e}")
    return DoosanBackend(motion, home_joints, gate=gate)
