"""cap_open (2026-12-03 판, cap_open_1203.zip 의 wrist_cap_open.py) 순서와 안전 조건. 카메라·로봇 없이."""
import math
import sys
import types

import numpy as np
import pytest

from robo_shot_bridge import cap_vision as cv
from robo_shot_bridge import robot_motion as rm

IDLE, BUSY = 0, 1


@pytest.fixture(autouse=True)
def fake_dsr(monkeypatch):
    monkeypatch.setitem(sys.modules, "DSR_ROBOT2", types.SimpleNamespace(DR_STATE_IDLE=IDLE))


class FakeRobot(rm.DoosanMotion):
    """Only what cap_open needs: a TCP pose that follows the moves, a force that rises on contact."""

    def __init__(self, handles, contact_at=None, grip_width=20.0):
        self.log = []
        self.pose = cv.zyz_pose_to_matrix([589.03, 126.40, 129.72, 11.99, 125.78, 81.09])
        self.joints = [0.0, 0.0, 90.0, 0.0, 30.0, 0.0]
        self.handles = list(handles)  # _capo_measure 결과 차례 (CapVisionError 면 못 봄)
        self.contact_at = contact_at  # 몇 번째 힘 감시 이동에서 닿는지
        self.watch_moves = -1
        self.grip_width = grip_width
        self.cap_vision = object()
        self._base_reference = 'base'
        self.polls = 0
        self.ik_pose = None

    # 상태 읽기
    def get_current_cartesian_position(self):
        return [float(v) for v in cv.matrix_to_zyz_pose(self.pose)]

    def get_current_joint_positions(self):
        return list(self.joints)

    def _wait(self, seconds):
        pass

    # 이동
    def move_joints(self, joints, velocity, acceleration):
        self.log.append(('movej', [round(v, 2) for v in joints]))
        self.joints = list(joints)
        if self.ik_pose is not None:
            self.pose = cv.zyz_pose_to_matrix(self.ik_pose)

    def inverse_kinematics(self, pose, solution_space=0):
        if solution_space != 0:
            raise RuntimeError('no solution')
        self.ik_pose = list(pose)
        return [5.0, 5.0, 120.0, 5.0, -28.0, self.joints[5] + 90.0]

    def move_task_position(self, pose, velocity, acceleration):
        self.log.append(('movel', velocity))
        self.pose = cv.zyz_pose_to_matrix(pose)

    def start_task_position(self, pose, velocity, acceleration):
        self.watch_moves += 1
        self.log.append(('watch', np.round(np.linalg.inv(self.pose) @ cv.zyz_pose_to_matrix(pose), 3)[:3, 3].tolist()))
        self.pose = cv.zyz_pose_to_matrix(pose)
        self.polls = 0

    def _check_motion(self):
        self.polls += 1
        return BUSY if self.polls < 20 else IDLE  # 힘 판정(최근 5개 이상)이 되도록 몇 번은 움직이는 중

    def get_tool_force(self, reference=None):
        touching = self.watch_moves == self.contact_at and self.polls >= 1
        return [0.0, 0.0, 9.0 if touching else 0.0, 0.0, 0.0, 0.0]

    def stop_motion(self):
        self.log.append(('stop',))

    def move_tool_relative_position(self, increments, velocity, acceleration):
        self.log.append(('tool', list(increments)))

    # 그리퍼·순응·TCP
    def nozzle_gripper_move(self, width_mm, wait_s):
        self.log.append(('gripper', width_mm))

    def nozzle_gripper_width(self):
        return self.grip_width

    def start_task_compliance(self, stiffness):
        self.log.append(('compliance_on',))

    def release_compliance(self):
        self.log.append(('compliance_off',))

    def select_cap_tcp(self):
        self.log.append(('cap_tcp',))

    def ensure_gripper_tcp(self):
        self.log.append(('gripper_tcp',))

    def clear_markers(self):
        pass

    def mark_target(self, aim_base, label='aim', holder_base=None):
        pass

    def _capo_measure(self):
        item = self.handles.pop(0) if self.handles else cv.CapVisionError('not seen')
        if isinstance(item, Exception):
            raise item
        return tuple(item), rm.CAP_OPEN_MEASURE_FRAMES, (0.0, 0.0, 0.0)


def kinds(log):
    return [e[0] for e in log]


def test_full_sequence_reaches_the_cap_grips_unscrews_and_pulls(monkeypatch):
    monkeypatch.setattr(rm, 'CAP_OPEN_TARGET_OFFSET_MM', (0.0, 0.0))
    # 3단계: rz 30°  4단계: 윗면 190mm → 100 내려감 → 90mm → 50 내려감 → 40mm 도착  5단계: 가까이서 (1, -2)mm
    robot = FakeRobot([(0, 0, 190, 30.0), (3, 4, 190, 0.0), (0, 0, 90, 0.0), (1, -2, 40, 0.0)], contact_at=3)
    robot.cap_open()
    log = robot.log
    assert log[0] == ('gripper_tcp',)
    assert log[1] == ('movej', rm.CAP_OPEN_START_J)  # 0단계 시작 자세
    assert log[2] == ('gripper', 0.0)  # 2단계 닫기
    assert log[3][0] == 'movej'  # 2단계 한 번의 관절 이동
    assert log[4] == ('movej', [5.0, 5.0, 120.0, 5.0, -28.0, round(rm.CAP_OPEN_START_J[5] + 90.0 + 30.0, 2)])  # 3단계 J6 +30°
    watches = [e[1] for e in log if e[0] == 'watch']
    assert watches[0] == pytest.approx([3, 4, 100])  # 4단계 1: 옆 보정 + 100mm
    assert watches[1] == pytest.approx([0, 0, 50])  # 4단계 2: 40mm 앞까지
    assert watches[2] == pytest.approx([1, -2, 0])  # 5단계 옆만
    assert watches[3] == pytest.approx([0, 0, 40 + rm.CAP_OPEN_PUSH_PAST_TOP_MM])  # 6단계 밀기
    assert ('gripper', rm.CAP_OPEN_GRIP_OPEN_MM) in log  # 5단계 20mm 열기
    i = kinds(log).index('compliance_on')
    assert log[i + 1] == ('gripper', 0.0)  # 7단계 순응 ON 뒤 닫기
    assert log[i + 2] == ('tool', [0, 0, 0, 0, 0, rm.CAP_OPEN_UNSCREW_DEG])  # 8단계
    assert log[i + 3] == ('compliance_off',)
    assert log[i + 4] == ('tool', [0, 0, -rm.CAP_OPEN_RETRACT_MM, 0, 0, 0])  # 9단계
    assert log[-1] == ('cap_tcp',)


def test_align_pose_is_shift_plus_j6_turn_plus_base_ry():
    robot = FakeRobot([])
    robot.cap_open_start()
    before = robot.pose.copy()
    robot.cap_open_align()
    after = cv.zyz_pose_to_matrix(robot.ik_pose)
    expected = robot._capo_rotation(1, rm.CAP_OPEN_ALIGN_RY_DEG) @ before[:3, :3] @ robot._capo_rotation(2, 90.0)
    assert after[:3, :3] == pytest.approx(expected, abs=1e-6)
    assert after[:3, 3] - before[:3, 3] == pytest.approx([0.0, 42.0, 0.0], abs=1e-6)


def test_align_falls_back_to_separate_moves_when_j3_is_too_large(monkeypatch):
    robot = FakeRobot([])
    robot.inverse_kinematics = lambda pose, s=0: [5.0, 5.0, 136.0, 5.0, -28.0, 90.0]  # J3 한계 넘음
    robot.cap_open_start()
    robot.cap_open_align()
    assert kinds(robot.log)[-3:] == ['movel', 'movej', 'movel']  # 이동 → J6 → ry


def test_no_contact_when_pushing_does_not_grip():
    robot = FakeRobot([(0, 0, 40, 0.0), (0, 0, 40, 0.0), (0, 0, 40, 0.0)], contact_at=None)
    with pytest.raises(RuntimeError, match='No contact'):
        robot.cap_open()
    assert 'compliance_on' not in kinds(robot.log)
    assert ('gripper', 0.0) not in robot.log[3:]  # 2단계 닫기 뒤로 다시 닫지 않음


def test_empty_grip_opens_and_releases_compliance():
    robot = FakeRobot([(0, 0, 40, 0.0), (0, 0, 40, 0.0), (0, 0, 40, 0.0)], contact_at=2, grip_width=10.5)
    with pytest.raises(RuntimeError, match='not gripped'):
        robot.cap_open()
    assert kinds(robot.log)[-2:] == ['gripper', 'compliance_off']
    assert robot.log[-2] == ('gripper', rm.CAP_OPEN_GRIP_OPEN_MM)
    assert 'tool' not in kinds(robot.log)  # 돌리지 않음


def test_unseen_handle_uses_the_remembered_base_position(monkeypatch):
    monkeypatch.setattr(rm, 'CAP_OPEN_TARGET_OFFSET_MM', (0.0, 0.0))
    robot = FakeRobot([(0, 0, 190, 0.0), cv.CapVisionError('hidden')])
    robot.cap_open_start()
    robot.cap_open_turn()
    (x, y, z, _), seen, _ = robot._capo_measure_handle()
    assert seen == 0 and (x, y, z) == pytest.approx((0.0, 0.0, 190.0), abs=1e-6)


def test_jumping_reading_is_ignored_once_then_accepted(monkeypatch):
    monkeypatch.setattr(rm, 'CAP_OPEN_TARGET_OFFSET_MM', (0.0, 0.0))
    robot = FakeRobot([(0, 0, 190, 0.0), (50, 0, 190, 0.0), (50, 0, 190, 0.0)])
    robot.cap_open_start()
    robot._capo_measure_handle(fresh=True)
    first = robot._capo_measure_handle()[0]
    second = robot._capo_measure_handle()[0]
    assert first[0] == pytest.approx(0.0, abs=1e-6)  # 튐 1번 → 기억값
    assert second[0] == pytest.approx(50.0, abs=1e-6)  # 연속 2번 → 받아들임


def test_target_offset_is_added_in_the_tcp_frame():
    robot = FakeRobot([(0, 0, 190, 0.0), (0, 0, 190, 0.0)])
    robot.cap_open_start()
    robot.cap_open_turn()
    (x, y, _, _), _, _ = robot._capo_measure_handle()
    assert (x, y) == pytest.approx(rm.CAP_OPEN_TARGET_OFFSET_MM, abs=1e-6)


def test_force_over_abort_limit_stops_with_an_error(monkeypatch):
    robot = FakeRobot([])
    robot.capo = {'handle_base': None, 'jumps': 0, 'off_base': np.zeros(3), 'handle_top': None, 'pushed': False}
    # 정지 상태 7번은 0N, 움직이기 시작하면 30N (> CAP_OPEN_ABORT_N) → 거리와 상관없이 바로 멈춘다
    rest = iter([0.0] * rm.CAP_OPEN_FORCE_REST_SAMPLES)
    robot.get_tool_force = lambda reference=None: [0.0, 0.0, next(rest, 30.0), 0, 0, 0]
    with pytest.raises(RuntimeError, match='Force too large'):
        robot._capo_move_watch(0, 0, 10, 8, 10)
    assert ('stop',) in robot.log


class _Arr:
    def __init__(self, values):
        self.values = np.array(values, dtype=float)

    def cpu(self):
        return self

    def numpy(self):
        return self.values

    def tolist(self):
        return self.values.tolist()

    def int(self):
        return _Arr(self.values.astype(int))


class _Model:
    def __init__(self, result):
        self.result = result

    def predict(self, *args, **kwargs):
        return [self.result]


def _models(bar_deg_image, cx=320.0, cy=240.0):
    class _Obb:
        xywhr = _Arr([[cx, cy, 80.0, 20.0, math.radians(bar_deg_image)]])
        conf = _Arr([0.9])

        def __len__(self):
            return 1

    obb = types.SimpleNamespace(obb=_Obb())
    det = types.SimpleNamespace(boxes=types.SimpleNamespace(xyxy=_Arr([[200, 150, 440, 330]]), cls=_Arr([0]),
                                                            conf=_Arr([0.9])), names={0: 'fuel_cap_attached'})
    return _Model(det), _Model(obb)


def test_analyze_gives_handle_point_and_finger_turn():
    import threading

    robot = FakeRobot([])
    detector, handle = _models(bar_deg_image=0.0)  # 영상에서 가로 막대
    robot.cap_vision = types.SimpleNamespace(_load_models=lambda: (detector, handle), _model_lock=threading.Lock())
    depth = np.full((480, 640), 200, dtype=np.uint16)  # 평평한 면 200mm
    camera = np.eye(4)  # 카메라 = TCP (방향 같음)
    x, y, z, rz = robot._capo_analyze(np.zeros((480, 640, 3), np.uint8), depth, camera, (600.0, 600.0, 320.0, 240.0))
    assert (x, y, z) == pytest.approx((0.0, 0.0, 200.0))  # 영상 중앙 = 광축 위
    assert rz == pytest.approx(-90.0)  # 막대가 TCP x 와 나란 → 손가락(x 로 닫힘)을 90° 돌려 가로지름
    detector, handle = _models(bar_deg_image=90.0)  # 세로 막대
    robot.cap_vision = types.SimpleNamespace(_load_models=lambda: (detector, handle), _model_lock=threading.Lock())
    assert robot._capo_analyze(np.zeros((480, 640, 3), np.uint8), depth, camera,
                               (600.0, 600.0, 320.0, 240.0))[3] == pytest.approx(0.0, abs=1e-6)
