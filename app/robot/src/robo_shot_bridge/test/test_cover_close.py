"""cover_close 1단계: 뒤로 물러난 뒤 보기 자세로 관절 이동."""

import pytest

from robo_shot_bridge import poses
from robo_shot_bridge import robot_motion as rm


def view_robot(reachable=True):
    robot = object.__new__(rm.DoosanMotion)
    pose = [600.0, 200.0, 150.0, 0.0, 0.0, 0.0]
    log = []
    robot.ensure_gripper_tcp = lambda: log.append("tcp")
    robot.get_current_cartesian_position = lambda: list(pose)
    robot._wait = lambda t: None

    def tool_move(inc, v, a):
        log.append(("tool", list(inc)))
        if reachable:
            pose[2] += inc[2]  # 툴 z = 베이스 z 로 가정
    robot.move_tool_relative_position = tool_move
    robot.move_joints = lambda j, v, a: log.append(("movej", list(j)))
    return robot, log


def test_cover_close_view_backs_off_100mm_then_joint_moves():
    robot, log = view_robot()
    robot.cover_close_view()
    assert log == ["tcp", ("tool", [0.0, 0.0, -100.0, 0.0, 0.0, 0.0]), ("movej", poses.COVER_CLOSE_VIEW_J)]


def test_cover_close_view_does_not_swing_when_the_back_off_failed():
    robot, log = view_robot(reachable=False)
    with pytest.raises(RuntimeError, match="Backing off did not happen"):
        robot.cover_close_view()
    assert not any(isinstance(e, tuple) and e[0] == "movej" for e in log)


class FakeCoverView:
    def __init__(self, push=(320.0, 240.0, 200.0), frames=5, push_frames=None):
        from robo_shot_bridge.cap_vision import CoverView
        if push_frames is None:
            push_frames = frames if push else 0
        self.view = CoverView(frames=frames, opened=frames, push=push, push_frames=push_frames)
        self.counts = []

    def measure_cover_3d(self, count=5):
        self.counts.append(count)
        return self.view

    def intrinsics(self):
        return (600.0, 600.0, 320.0, 240.0)

    def flange_to_camera_pose(self):
        import numpy as np
        return np.eye(4)


def touch_robot(push=(320.0, 240.0, 200.0), contact=True, travel=None):
    import numpy as np
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = FakeCoverView(push)
    pose = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]  # 툴 = 베이스, 카메라 = 플랜지
    log = []
    robot.ensure_gripper_tcp = lambda: log.append("tcp")
    robot.force_grip_closed = lambda: log.append("close")
    robot._wait = lambda t: None
    robot.get_current_cartesian_position = lambda: list(pose)
    robot.get_current_tool_flange_position = lambda: [0.0] * 6
    robot.mark_target = lambda *a: None
    robot.clear_markers = lambda: None

    def side(inc, v, a, f):
        log.append(("side", [round(x, 1) for x in inc[:3]]))
        return False
    robot.move_tool_watching_force = side

    def push(distance, v, a, f):
        log.append(("push", round(distance, 1), f))
        pose[2] += distance if travel is None else travel
        return contact
    robot.push_until_opposing_force = push
    return robot, log


def test_cover_close_touch_closes_finds_and_pushes_to_contact():
    robot, log = touch_robot()
    robot.cover_close_touch()
    assert log[:2] == ["tcp", "close"]
    # 누르는 곳이 정면 200mm, 실제 손끝은 TCP 보다 20mm 짧다 → 220mm + 지나칠 여유
    assert ("push", 200.0 + rm.COVER_TIP_SHORT_MM + rm.COVER_CLOSE_TOUCH_PAST_MM, rm.COVER_CLOSE_TOUCH_FORCE_N) in log
    assert not any(isinstance(e, tuple) and e[0] == "side" for e in log)  # 이미 축 위


def test_cover_close_touch_stops_without_contact_or_push_point():
    robot, log = touch_robot(contact=False)
    with pytest.raises(RuntimeError, match="No contact"):
        robot.cover_close_touch()
    robot, log = touch_robot(push=None)
    with pytest.raises(RuntimeError, match="Push point not found"):
        robot.cover_close_touch()
    assert not any(isinstance(e, tuple) for e in log)


def push_robot(result="pressed"):
    import numpy as np
    robot = object.__new__(rm.DoosanMotion)
    pose = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    log = []
    robot.cover_touch_flange = np.eye(4)
    robot.flange_error = lambda flange: (0.0, 0.0)
    robot.ensure_gripper_tcp = lambda: None
    robot._wait = lambda t: None
    robot.get_current_cartesian_position = lambda: list(pose)

    def tool_move(inc, v, a):
        log.append(("tool", [round(x, 1) for x in inc[:3]]))
        for i in range(3):
            pose[i] += inc[i]
    robot.move_tool_relative_position = tool_move
    robot.start_task_compliance = lambda k: log.append("compliance_on")
    robot.release_compliance = lambda: log.append("compliance_off")
    robot.stop_motion = lambda: log.append("stop")
    robot.tool_z_axis = lambda pose: np.array([0.0, 0.0, 1.0])

    def start_move(inc, v, a):
        log.append(("in", inc[2]))
        pose[2] += inc[2]
    robot.start_tool_relative_position = start_move
    robot.wait_for_motion = lambda: None

    def press(start_pose):
        log.append("press")
        pose[2] += 12.0
        if result == "raise":
            raise RuntimeError("force read failed")
        return result, 5.4 if result == "pressed" else 2.0, 12.0
    robot.press_cover_close = press
    robot.move_joints = lambda joints, v, a: log.append(("movej", joints))
    return robot, log


def test_cover_close_push_moves_at_a_right_angle_presses_then_backs_off():
    robot, log = push_robot()
    robot.cover_close_push()
    assert log == ["compliance_on", ("in", rm.COVER_CLOSE_IN_MM), "compliance_off",
                   ("tool", [rm.COVER_CLOSE_SIDE_MM, 0.0, 0.0]), ("tool", [0.0, 0.0, rm.COVER_CLOSE_FORWARD_MM]),
                   "press", ("tool", [0.0, 0.0, -rm.COVER_CLOSE_RETRACT_MM]),
                   ("movej", list(rm.poses.HOME))]  # 마지막에 home
    assert rm.COVER_CLOSE_PUSH_FORCE_N == 5.0 and rm.COVER_CLOSE_FORWARD_MM == 70.0


@pytest.mark.parametrize("result, message", [("limit", "No 5 N"), ("overforce", "too high"),
                                             ("raise", "force read failed")])
def test_cover_close_push_always_backs_off(result, message):
    robot, log = push_robot(result)
    with pytest.raises(RuntimeError, match=message):
        robot.cover_close_push()
    assert log[-1] == ("tool", [0.0, 0.0, -rm.COVER_CLOSE_RETRACT_MM])


def test_cover_close_does_not_go_home_when_the_back_off_failed():
    robot, log = push_robot()
    move = robot.move_tool_relative_position
    robot.move_tool_relative_position = lambda inc, v, a: None if inc[2] < 0 else move(inc, v, a)
    with pytest.raises(RuntimeError, match="Backing off did not happen"):
        robot.cover_close_push()
    assert not any(isinstance(e, tuple) and e[0] == "movej" for e in log)


def test_press_cover_close_stops_at_the_force_in_1mm_steps(monkeypatch):
    import numpy as np
    monkeypatch.setattr(rm, "FORCE_LOG_DIR", None)
    robot = object.__new__(rm.DoosanMotion)
    robot._wait = lambda t: None
    robot._base_reference = "base"
    robot.tool_z_axis = lambda pose: np.array([1.0, 0.0, 0.0])
    moves, forces = [], iter([[0.0, 0.0, 0.0], [0.5, 0.0, 0.0], [2.0, 0.0, 0.0], [5.5, 0.0, 0.0]])
    robot.get_tool_force = lambda ref: next(forces) + [0.0, 0.0, 0.0]
    robot.move_task_position = lambda p, v, a: moves.append(round(p[0], 1))
    result, force, pushed = robot.press_cover_close([100.0, 0.0, 200.0, 0.0, 90.0, 0.0])
    assert (result, pushed) == ("pressed", 3.0) and force == pytest.approx(5.5)
    assert moves == [101.0, 102.0, 103.0]


def test_cover_close_push_needs_the_touch_first():
    robot, log = push_robot()
    robot.cover_touch_flange = None
    with pytest.raises(RuntimeError, match="cover_close_touch first"):
        robot.cover_close_push()
    assert log == []


def test_open_cover_push_point_uses_double_frames_and_one_hit_is_enough():
    robot, log = touch_robot()
    robot.cap_vision = FakeCoverView(frames=rm.COVER_CLOSE_PUSH_FRAMES, push_frames=1)
    robot.locate_open_cover_push_point()  # 10 프레임 중 1번만 잡혀도 멈추지 않는다
    assert robot.cap_vision.counts == [rm.COVER_CLOSE_PUSH_FRAMES] and rm.COVER_CLOSE_PUSH_FRAMES == 10


def test_open_cover_push_point_not_seen_at_all_stops():
    robot, log = touch_robot()
    robot.cap_vision = FakeCoverView(push=None, frames=rm.COVER_CLOSE_PUSH_FRAMES)
    with pytest.raises(RuntimeError, match="Push point not found"):
        robot.locate_open_cover_push_point()
