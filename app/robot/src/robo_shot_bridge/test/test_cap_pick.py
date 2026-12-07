"""cap_pick 의 순서와 안전 조건 (카메라·로봇 없이)."""

import json

import numpy as np
import pytest

from robo_shot_bridge import dot_vision as dv
from robo_shot_bridge import robot_motion as rm
from robo_shot_bridge.rg2_feedback import RG2State


class Gripper:
    def __init__(self, holds=True):
        self.width, self.holds, self.gripped, self.commands = 0.5, holds, False, []

    def read(self):
        return RG2State(self.width, self.width + 10.0, 2 if self.gripped else 0)

    def move(self, width, force):
        self.commands.append(width)
        self.gripped = width == 0.0 and self.holds
        self.width = 10.9 if self.gripped else width


def pick_robot(monkeypatch, tmp_path, holds=True, middle=(610.0, 220.0, 145.0)):
    record = {"holder": {"middle": [600.0, 240.0, 145.0], "angle_deg": -163.0}}
    record.update({key: np.eye(4).tolist() for key in ["view"] + [k for k, _ in dv.TEACH_PICK_POSES]})
    teach = tmp_path / "teach_pick.json"
    teach.write_text(json.dumps(record))
    monkeypatch.setattr(dv, "TEACH_PICK_FILE", teach)
    monkeypatch.setattr(dv, "measure_holder", lambda vision, count: (np.array(middle), -163.0))
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = object()
    robot.rg2 = Gripper(holds)
    robot._wait = lambda t: None
    robot._base_reference = "base"
    log = []
    for name in ("ensure_gripper_tcp", "return_to_cover_start", "move_to_cap_store_view",
                 "require_tf_matches_controller", "ensure_cap_tcp", "clear_markers"):
        setattr(robot, name, lambda *args: None)  # return_to_cover_start 등은 속도 배율을 받는다
    robot.force_grip_closed = lambda: None
    robot.tcp = "GripperCap"
    robot.get_current_tcp_name = lambda: robot.tcp
    robot.set_tcp = lambda name: setattr(robot, "tcp", name)
    robot.require_flange_at = lambda *args: None
    robot.flange_error = lambda flange: (0.0, 0.0)
    robot.get_current_joint_positions = lambda: [0.0] * 6
    robot.nearest_joint_solution = lambda pose, joints: [0.0] * 6
    robot.move_to_pose_by_joints = lambda pose, joints, speed_scale=1.0: log.append("joints")
    robot.get_current_cartesian_position = lambda: [0.0] * 6
    robot.require_cap_gripped = lambda when: None
    robot.return_to_cover_start = lambda speed_scale=1.0: log.append("cover_start")
    robot.start_task_compliance = lambda stiffness: log.append("compliance_on")
    robot.release_compliance = lambda: log.append("compliance_off")
    robot.select_cap_tcp = lambda: log.append("cap_tcp")
    robot.pushed = [0.0, 0.0, 6.0]  # 커버까지 더 민 거리 (베이스)
    robot.touches = True
    robot.push_until_opposing_force = lambda d, v, a, f: log.append(("push", d, f)) or robot.touches
    robot.get_current_tool_flange_position = lambda: list(robot.pushed) + [0.0, 0.0, 0.0]
    robot.stop_motion = lambda: None
    robot.move_flange_watching_force = lambda flange, z, v, name, reference=None: log.append(
        (name, np.round(flange[:3, 3], 1).tolist(), reference))
    return robot, log


def test_cap_pick_opens_partly_grips_and_carries_through_the_taught_poses(monkeypatch, tmp_path):
    robot, log = pick_robot(monkeypatch, tmp_path)
    robot.cap_pick()
    assert robot.rg2.commands == [rm.CAP_PICK_OPEN_WIDTH_MM, 0.0]
    assert [e if isinstance(e, str) else e[0] for e in log] == [
        "cover_start", "joints", "pre", "grip", "compliance_on", "push", "compliance_off", "cap_tcp", "lift", "view", "joints",
        "cover_start"]
    moves = [e for e in log if not isinstance(e, str) and e[0] != "push"]
    assert moves[0][1] == [10.0, -20.0, 0.0]  # 거치대가 움직인 만큼
    assert moves[-1][1] == [0.0, 0.0, 0.0]  # 보기 자세는 티칭 그대로 (옮기지 않는다)
    assert ("push", rm.DOT_STORE_SEAT_MAX_MM, rm.CAP_PICK_PUSH_FORCE_N) in log
    assert moves[2][1] == [0.0, 0.0, 6.0]  # lift 도 더 민 만큼 옮긴다
    assert [e[2] for e in moves if e[0] != "push"] == [None, None, "base", "base"]


def test_cap_pick_reopens_and_does_not_lift_when_the_grip_fails(monkeypatch, tmp_path):
    robot, log = pick_robot(monkeypatch, tmp_path, holds=False)
    with pytest.raises(RuntimeError, match="not gripped"):
        robot.cap_pick()
    assert robot.rg2.commands == [rm.CAP_PICK_OPEN_WIDTH_MM, 0.0, rm.CAP_PICK_OPEN_WIDTH_MM]
    assert "lift" not in [e[0] for e in log if not isinstance(e, str)]


def test_cap_pick_does_not_move_to_a_far_holder_or_without_a_measurement(monkeypatch, tmp_path):
    robot, log = pick_robot(monkeypatch, tmp_path, middle=(600.0, 240.0, 175.0))
    with pytest.raises(RuntimeError, match="too far"):
        robot.cap_pick_approach()
    for part in (robot.cap_pick_grip, robot.cap_pick_carry):
        with pytest.raises(RuntimeError, match="cap_pick_approach first"):
            part()
    assert not [e for e in log if not isinstance(e, str)] and robot.rg2.commands == []


@pytest.mark.parametrize("start_tcp", ["GripperCap", "Pump", "GripperDA_v1"])
def test_cap_pick_selects_the_gripper_tcp_when_the_gripper_is_empty(monkeypatch, tmp_path, start_tcp):
    robot, log = pick_robot(monkeypatch, tmp_path)
    robot.tcp = start_tcp
    robot.cap_pick_approach()
    assert robot.tcp == rm.GRIPPER_TCP


def test_cap_pick_keeps_the_tcp_when_something_is_gripped(monkeypatch, tmp_path):
    robot, log = pick_robot(monkeypatch, tmp_path)
    robot.tcp = "Pump"
    robot.rg2.gripped = True
    with pytest.raises(RuntimeError, match="empty"):
        robot.cap_pick_approach()
    assert robot.tcp == "Pump" and log == []


def test_cap_pick_does_not_close_when_the_cover_is_not_touched(monkeypatch, tmp_path):
    robot, log = pick_robot(monkeypatch, tmp_path)
    robot.touches = False
    robot.cap_pick_approach()
    with pytest.raises(RuntimeError, match="Did not touch the cover.*5 attempts"):
        robot.cap_pick_grip()
    attempts = rm.CAP_PICK_TOUCH_RETRIES + 1
    assert robot.rg2.commands == [rm.CAP_PICK_OPEN_WIDTH_MM] * attempts  # 한 번도 닫지 않았다
    names = [e if isinstance(e, str) else e[0] for e in log]
    assert names.count("push") == attempts and "cap_tcp" not in names


def test_cap_pick_backs_out_measures_again_and_succeeds_on_a_retry(monkeypatch, tmp_path):
    robot, log = pick_robot(monkeypatch, tmp_path)
    results = iter([False, True])
    robot.push_until_opposing_force = lambda d, v, a, f: log.append(("push", d, f)) or next(results)
    robot.cap_pick_approach()
    log.clear()
    robot.cap_pick_grip()
    assert [e if isinstance(e, str) else e[0] for e in log] == [
        "grip", "compliance_on", "push", "compliance_off",
        "pre", "view", "pre",  # 왔던 길로 물러나 다시 재고 접근
        "grip", "compliance_on", "push", "compliance_off", "cap_tcp"]
    assert robot.rg2.commands[-1] == 0.0
