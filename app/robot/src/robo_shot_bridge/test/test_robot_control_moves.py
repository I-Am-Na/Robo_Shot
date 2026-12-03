"""robot_control m (자세 상수로 이동) 은 관절 이동을 쓴다."""

import pytest

from robo_shot_bridge import robot_control as rc
from robo_shot_bridge import robot_motion as rm


def m_robot(tcp=rm.GRIPPER_TCP, joints=(10.0, 0.0, 120.0, 0.0, 30.0, 0.0)):
    class Robot:
        started = []

        def require_autonomous_mode(self):
            pass

        def get_current_tcp_name(self):
            return tcp

        def get_current_joint_positions(self):
            return [0.0] * 6

        def nearest_joint_solution(self, pose, current):
            return None if joints is None else list(joints)

        def tcp_pose(self, pose):
            return list(pose)

        def start_joint_position(self, j, v, a):
            self.started.append(("movej", list(j)))

        def start_task_position(self, *args):
            pytest.fail("m must not use a straight-line move")
    return Robot()


@pytest.fixture
def answers(monkeypatch):
    monkeypatch.setattr(rc, "get_cartesian_pose_constants", lambda: {"COVER_START": [1.0] * 6})
    monkeypatch.setattr(rc, "choose_pose_constant", lambda pose_map: "COVER_START")
    monkeypatch.setattr(rc, "confirm_action", lambda prompt: True)
    monkeypatch.setattr(rc, "move_ignoring_contact", lambda robot, start: start() or "done")


def test_m_moves_by_joints(answers):
    robot = m_robot()
    rc.move_to_pose_constant(robot)
    assert robot.started == [("movej", [10.0, 0.0, 120.0, 0.0, 30.0, 0.0])]


@pytest.mark.parametrize("tcp,joints", [("CapClose_Y-100", (0, 0, 90, 0, 30, 0)), (rm.GRIPPER_TCP, None),
                                        (rm.GRIPPER_TCP, (0, 0, 134.5, 0, 30, 0))])
def test_m_refuses_unknown_tcp_no_ik_or_j3_limit(answers, tcp, joints):
    robot = m_robot(tcp, joints)
    robot.started = []
    rc.move_to_pose_constant(robot)
    assert robot.started == []


def test_t_and_m_moves_do_not_read_the_force():
    class Robot:
        log = []

        def get_tool_force(self):
            pytest.fail("m/t must not watch the force")

        def wait_for_motion(self, *args):
            assert args == ()
            self.log.append("waited")

        def stop_motion(self):
            self.log.append("stop")
    robot = Robot()
    assert rc.move_ignoring_contact(robot, lambda: robot.log.append("start")) == "done"
    rc.report_compliant_adjustment(robot, lambda: robot.log.append("start"), "Tool-relative adjustment")
    assert robot.log == ["start", "waited", "start", "waited"]


def test_joint_constants_are_not_offered_as_cartesian_poses():
    names = rc.get_cartesian_pose_constants()
    assert "COVER_START" in names and not any(name.endswith("_J") for name in names)


def test_a_move_that_never_starts_is_reported():
    class Robot:
        def wait_for_motion(self, *args):
            return False
    assert rc.move_ignoring_contact(Robot(), lambda: None) == "stopped"
