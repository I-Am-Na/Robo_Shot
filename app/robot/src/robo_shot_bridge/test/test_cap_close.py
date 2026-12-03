"""cap_close 의 순서와 안전 조건 (카메라·로봇 없이)."""

import types

import numpy as np
import pytest

from robo_shot_bridge import robot_motion as rm
from robo_shot_bridge.rg2_feedback import RG2State

POINT = np.array([700.0, 150.0, 120.0])


def close_robot(normal=(-1.0, 0.0, 0.0), contact=True, rotate_ok=True, released=True, travel=20.0):
    """툴 z = 베이스 +x 인 자세에서 입구를 정면으로 보는 가짜 로봇."""
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = object()
    normal = np.array(normal, dtype=float) / np.linalg.norm(normal)
    pose = [500.0, 150.0, 120.0, 0.0, 90.0, 0.0]
    log = []
    robot.get_current_cartesian_position = lambda: list(pose)
    robot.get_current_joint_positions = lambda: [0.0] * 6
    robot.locate_inlet = lambda required=True: (POINT.copy(), normal)
    for name in ("clear_markers", "select_cap_close_tcp"):
        setattr(robot, name, lambda: None)
    robot.mark_target = lambda *args: None
    robot.base_z_in_tool = lambda mm: rm.DoosanMotion.base_vector_in_tool(robot, [0.0, 0.0, mm])
    robot.require_cap_gripped = lambda when: log.append("grip?")
    robot._wait = lambda t: None

    def joints(p, ref):
        log.append(("mid", [round(v, 1) for v in p[:3]]))
        pose[:] = list(p)
    robot.move_to_pose_by_joints = joints

    def watch(inc, v, a, f):
        log.append(("approach", [round(x, 1) for x in inc[:3]]))
        rot = rm.DoosanMotion.tool_z_axis  # noqa: F841
        from robo_shot_bridge import cap_vision as cv
        pose[:3] = list(np.array(pose[:3]) + cv.zyz_pose_to_matrix(pose)[:3, :3] @ np.array(inc[:3]))
        return False
    robot.move_tool_watching_force = watch

    def push(distance, v, a, f):
        if f == rm.CAP_OPEN_CONTACT_FORCE_N:  # 다가가기 (닿으면 안 된다)
            log.append(("approach", [0.0, 0.0, round(distance, 1)]))
            from robo_shot_bridge import cap_vision as cv
            pose[:3] = list(np.array(pose[:3]) + cv.zyz_pose_to_matrix(pose)[:3, :3] @ [0.0, 0.0, distance])
            return False
        log.append(("contact", distance))
        from robo_shot_bridge import cap_vision as cv
        if contact:
            pose[:3] = list(np.array(pose[:3]) + cv.zyz_pose_to_matrix(pose)[:3, :3] @ [0.0, 0.0, travel])
        return contact
    robot.push_until_opposing_force = push
    robot.start_task_compliance = lambda s: log.append("compliance_on")
    robot.release_compliance = lambda: log.append("compliance_off")
    robot.presses = []
    robot.start_tool_relative_position = lambda inc, v, a: robot.presses.append(inc[2]) or log.append(("rotate", inc[5]))

    def wait_for_motion(*args):
        if not rotate_ok:
            raise RuntimeError("rotate failed")
    robot.wait_for_motion = wait_for_motion
    robot.stop_motion = lambda: log.append("stop")
    robot.grip_open = lambda: log.append("open")
    robot.check_grip = lambda w: (False, RG2State(80.0, 90.0, 0 if released else 2))
    robot.set_tcp = lambda name: log.append(("tcp", name))
    robot.move_tool_relative_position = lambda inc, v, a: log.append(("retract", inc[2]))
    return robot, log


def test_cap_close_lines_up_with_the_inlet_then_screws_and_releases(monkeypatch):
    monkeypatch.setattr(rm, "CAP_CLOSE_FINAL_DROP_MM", 5.0)  # 내리기 단계까지 확인
    robot, log = close_robot()
    robot.cap_close_approach()
    robot.cap_close_screw()
    names = [e if isinstance(e, str) else e[0] for e in log]
    assert names == ["grip?", "mid", "approach", "approach", "grip?", "contact", "compliance_on", "rotate", "open",
                     "compliance_off", "tcp", "retract"]
    trim = rm.CAP_CLOSE_TRIM_MM
    assert log[1][1] == pytest.approx([700.0 - rm.CAP_CLOSE_MID_MM + trim[0], 150.0 + trim[1], 120.0 + trim[2]], abs=0.1)
    assert log[2][1] == [0.0, 0.0, rm.CAP_CLOSE_MID_MM - rm.CAP_CLOSE_APPROACH_MM]
    from robo_shot_bridge import cap_vision as cv
    down = cv.zyz_pose_to_matrix([0, 0, 0, 0, 90, 0])[:3, :3] @ np.array(log[3][1])
    assert down == pytest.approx([0.0, 0.0, -rm.CAP_CLOSE_FINAL_DROP_MM], abs=0.1)  # 베이스 -z 로 내림
    assert ("contact", rm.CAP_CLOSE_APPROACH_MM + rm.CAP_CLOSE_PAST_MM) in log
    assert ("rotate", -rm.CAP_UNSCREW_DEG) in log  # cap_open 의 반대 방향
    assert ("tcp", rm.GRIPPER_TCP) in log and log[-1] == ("retract", -rm.CAP_RETRACT_DISTANCE)


def test_cap_close_refuses_a_steep_inlet_axis():
    robot, log = close_robot(normal=(-0.7, 0.0, 0.7))  # 45도
    with pytest.raises(RuntimeError, match="not tilting"):
        robot.cap_close_approach()
    assert [e for e in log if e != "grip?"] == []


@pytest.mark.parametrize("contact,rotate_ok", [(False, True), (True, False)])
def test_cap_close_keeps_the_cap_when_seating_or_turning_fails(contact, rotate_ok):
    robot, log = close_robot(contact=contact, rotate_ok=rotate_ok)
    robot.cap_close_approach()
    with pytest.raises(RuntimeError):
        robot.cap_close_screw()
    assert "open" not in log and ("tcp", rm.GRIPPER_TCP) not in log


def test_cap_close_does_not_back_off_while_still_gripping():
    robot, log = close_robot(released=False)
    with pytest.raises(RuntimeError, match="release not confirmed"):
        robot.cap_close_approach()
        robot.cap_close_screw()
    assert not any(isinstance(e, tuple) and e[0] == "retract" for e in log)


def test_cap_close_screw_needs_the_approach():
    robot, log = close_robot()
    with pytest.raises(RuntimeError, match="cap_close_approach first"):
        robot.cap_close_screw()


def test_cap_close_does_not_run_until_the_grip_offset_is_measured(monkeypatch):
    monkeypatch.setattr(rm, "CAP_CLOSE_GRIP_FROM_CENTER_MM", None)
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_tcp_name = lambda: rm.CAP_TCP
    robot.set_tcp = lambda name: pytest.fail("must not change the TCP")
    with pytest.raises(NotImplementedError, match="CAP_CLOSE_GRIP_FROM_CENTER_MM"):
        robot.select_cap_close_tcp()


def test_cap_close_tcp_sits_on_the_cap_axis(monkeypatch):
    monkeypatch.setattr(rm, "CAP_CLOSE_GRIP_FROM_CENTER_MM", -10.5)
    robot = object.__new__(rm.DoosanMotion)
    tcp = {"now": rm.CAP_TCP}
    registered = []
    robot.get_current_tcp_name = lambda: tcp["now"]

    def set_tcp(name):
        if name not in [n for n, _ in registered]:
            raise RuntimeError("unknown TCP")
        tcp["now"] = name
    robot.set_tcp = set_tcp
    robot.register_tcp = lambda name, offset: registered.append((name, list(offset)))
    robot.select_cap_close_tcp()
    assert registered == [("CapClose_Y-105", [0.0, -10.5, 265.0, 0.0, 0.0, 0.0])]
    assert tcp["now"] == "CapClose_Y-105"


def test_cap_close_does_not_release_after_an_early_false_contact():
    robot, log = close_robot(travel=1.0)  # 출발하자마자 '접촉'
    robot.cap_close_approach()
    with pytest.raises(RuntimeError, match="before the inlet"):
        robot.cap_close_screw()
    assert "open" not in log and not any(isinstance(e, tuple) and e[0] == "rotate" for e in log)


@pytest.mark.parametrize("touches", [True, False])
def test_push_pushes_under_compliance_until_3n(touches):
    robot, log = close_robot(contact=touches)
    robot.get_current_tcp_name = lambda: "CapClose_Y-100"
    if touches:
        robot.cap_close_push()
    else:
        with pytest.raises(RuntimeError, match="still gripping"):
            robot.cap_close_push()
    names = [e if isinstance(e, str) else e[0] for e in log]
    if touches:  # 감지 뒤 순응 제어 그대로 4mm 더 민다
        assert names == ["grip?", "compliance_on", "contact", "rotate", "compliance_off"]
        assert robot.presses == [rm.CAP_CLOSE_EXTRA_PUSH_MM] and log[3] == ("rotate", 0.0)
    else:
        assert names == ["grip?", "compliance_on", "contact", "compliance_off"]
    assert "open" not in log


def test_turn_turns_about_the_cap_axis_then_releases():
    robot, log = close_robot()
    robot.get_current_tcp_name = lambda: "CapClose_Y-100"
    robot.select_cap_close_tcp = lambda: log.append("cap_axis_tcp")
    robot.cap_close_turn()
    names = [e if isinstance(e, str) else e[0] for e in log]
    assert names == ["grip?", "cap_axis_tcp", "compliance_on", "rotate", "open", "compliance_off", "tcp", "retract"]
    assert ("rotate", -rm.CAP_UNSCREW_DEG) in log


def test_turning_presses_in_gently():
    robot, log = close_robot()
    robot.get_current_tcp_name = lambda: "CapClose_Y-100"
    robot.select_cap_close_tcp = lambda: None
    robot.cap_close_turn()
    assert robot.presses == [rm.CAP_CLOSE_TURN_PRESS_MM] and rm.CAP_CLOSE_TURN_PRESS_MM > 0


def test_cap_close_runs_approach_push_and_turn():
    robot = object.__new__(rm.DoosanMotion)
    calls = []
    robot.cap_close_approach = lambda: calls.append("approach")
    robot.cap_close_push = lambda: calls.append("push")
    robot.cap_close_turn = lambda: calls.append("turn")
    robot.cap_close_screw = lambda: calls.append("screw")
    robot.cap_close()
    assert calls == ["approach", "push", "turn"]
