import math
import sys
import types

import numpy as np
import pytest

from robo_shot_bridge import cap_vision as cv
from robo_shot_bridge import robot_motion as rm


# --- 각도 계산 ---

def test_bar_from_corners_long_side_is_direction():
    # 가로로 긴 바 (100x20), 30° 회전
    a = math.radians(30)
    u, v = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
    c = np.array([400.0, 300.0])
    corners = [c + 50 * u + 10 * v, c - 50 * u + 10 * v, c - 50 * u - 10 * v, c + 50 * u - 10 * v]
    cx, cy, deg, width = cv.bar_from_corners(corners)
    assert (cx, cy) == pytest.approx((400.0, 300.0), abs=0.5)
    assert deg == pytest.approx(30.0, abs=0.5)
    assert width == pytest.approx(20.0, abs=0.5)


def test_pick_handle_only_inside_cap_box():
    bars = [(10, 10, 0.0, 5, 0.99), (150, 150, 45.0, 5, 0.6)]
    assert cv.pick_handle(bars, [(100, 100, 200, 200)])[2] == 45.0
    assert cv.pick_handle(bars, [(300, 300, 400, 400)]) is None


def test_mean_axis_across_wrap():
    mean, spread = cv.mean_axis_deg([179.0, 1.0, 0.0])
    assert cv.wrap_axis_deg(mean) == pytest.approx(0.0, abs=0.5)
    assert spread == pytest.approx(1.0, abs=0.5)


def test_gripper_rz_makes_fingers_perpendicular():
    # 카메라 축 = TCP 축 이면 영상 방향 그대로
    assert cv.image_axis_to_tcp_deg(30.0, np.eye(3)) == pytest.approx(30.0)
    # 바 0°, 손가락 0° → 90° 돌리면 수직 (대칭이라 -90~90 범위)
    assert abs(cv.gripper_rz_deg(0.0, 0.0)) == pytest.approx(90.0)
    assert cv.gripper_rz_deg(30.0, 0.0) == pytest.approx(-60.0)  # 120° 와 같은 축
    assert cv.gripper_rz_deg(-90.0, 0.0) == pytest.approx(0.0)  # 이미 수직


def test_camera_rotated_90_about_tcp_z():
    rz90 = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    assert cv.image_axis_to_tcp_deg(0.0, rz90) == pytest.approx(90.0)
    pose = [0, 0, 0, 0, 0, 0]
    rot = cv.camera_to_tcp_rotation(rz90, cv.zyz_pose_to_matrix(pose), cv.zyz_pose_to_matrix(pose))
    assert rot == pytest.approx(rz90)


def test_draw_analysis_marks_chosen_handle():
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    corners = [[250, 230], [390, 230], [390, 250], [250, 250]]
    bar = (320.0, 240.0, 0.0, 20.0, 0.9, corners)
    a = cv.Analysis(boxes=[(200, 180, 440, 300, "fuel_cap_attached", 0.95)],
                    caps=[(200, 180, 440, 300)], bars=[bar], chosen=bar)
    img = cv.draw_analysis(frame, a, ["status"])
    assert img.shape == frame.shape and frame.sum() == 0  # 원본은 그대로
    assert tuple(img[240, 320]) == (0, 0, 255)  # 선택된 손잡이 중심 = 빨강
    assert img[180, 300].tolist() == [0, 200, 0]  # 캡 박스 = 초록


# --- cap_open 순서 ---

IDLE, BUSY = 0, 1
COMPLIANCE_LOG = []
MOVE_POLLS = 3  # 가짜 비동기 이동은 이만큼 상태를 읽으면 끝난다


@pytest.fixture(autouse=True)
def fake_dsr(monkeypatch):
    monkeypatch.setitem(sys.modules, "DSR_ROBOT2", types.SimpleNamespace(
        DR_STATE_IDLE=IDLE,
        task_compliance_ctrl=lambda stx: COMPLIANCE_LOG.append(("compliance_on", tuple(stx))) or 0,
        release_compliance_ctrl=lambda: COMPLIANCE_LOG.append(("compliance_off",)) or 0,
        get_tcp=lambda: rm.GRIPPER_TCP,  # 기본은 그리퍼 TCP 가 선택된 상태
    ))
    COMPLIANCE_LOG.clear()
    monkeypatch.setattr(rm, "FORCE_BASELINE_SAMPLES", 2)
    monkeypatch.setattr(rm, "FORCE_SAMPLE_INTERVAL", 0.0)
    monkeypatch.setattr(rm, "CAP_VIEW_BOTH_SIDES", False)  # 양쪽 보기는 따로 시험
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", False)  # B쪽으로 돌기도 따로 시험
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", False)  # 실제 RG2 에 접속하지 않게. 잡기 확인은 따로 시험


class FakeVision:
    """readings: 손잡이 측정값 차례. boxes: 캡 박스 측정값 차례 (다 쓰면 캡 박스가 안 보이는 것으로)."""

    def __init__(self, readings=(), boxes=()):
        it = iter(readings)
        box_it = iter(boxes)

        def measure():
            r = next(it)
            if isinstance(r, Exception):
                raise r
            return r

        def measure_box():
            r = next(box_it, cv.CapVisionError("no cap box"))
            if isinstance(r, Exception):
                raise r
            return r

        self.measure_handle_3d = measure
        self.measure_cap_box_3d = measure_box

    def intrinsics(self):
        return (600.0, 600.0, 320.0, 240.0)

    def flange_to_camera(self):
        return np.eye(3)

    def flange_to_camera_pose(self):
        return np.eye(4)  # 가짜 변환은 모두 단위행렬 → TCP = 카메라

    def set_status(self, text):
        self.status = text


def make_motion(contact_move=None):
    """contact_move: 몇 번째 비동기 이동(0부터)에서 힘 반력이 생기는지. None 이면 접촉 없음."""
    log = []
    state = {"async": -1, "polls": 0, "moving": False}

    def amovel(pos, vel=None, acc=None, ref=None, mod=None):
        state["async"] += 1
        log.append(("amovel", list(pos), vel))
        state["moving"], state["polls"] = True, 0
        return 0

    def check_motion():
        if state["moving"]:
            state["polls"] += 1
            if state["polls"] > MOVE_POLLS and state["async"] != contact_move:
                state["moving"] = False
        return BUSY if state["moving"] else IDLE

    def set_do(index, value):
        log.append(("do", index, value))
        COMPLIANCE_LOG.append(("do", index, value))
        return 0

    def movel(pos, vel=None, acc=None, ref=None, mod=None):
        log.append(("movel", list(pos), vel))  # 동기 이동
        return 0

    joints = [0.0, 0.0, 90.0, 0.0, 90.0, -20.0]

    def movej(pos, vel=None, acc=None):
        log.append(("movej", list(pos)))
        joints[:] = pos
        return 0

    m = rm.DoosanMotion(
        # 툴 방향은 J6 를 따라 z 로 돈다 (ZYZ 의 둘째 각 0 → Rz(첫째+셋째))
        get_current_posj=lambda: list(joints), get_current_posx=lambda ref=None: ([0, 0, 0, 0, 0, joints[5] + 20.0], 0),
        movej=movej, movel=movel, movec=None, amovel=amovel, amovec=None,
        check_motion=check_motion, mwait=lambda: None, set_digital_output=set_do, wait=lambda s: None,
        on=1, off=0, base_reference=0, tool_reference=1, set_robot_mode=None, manual_mode=0,
        autonomous_mode=1, relative_motion_mode=1, get_robot_mode=None, node=None,
    )

    def force():
        if state["moving"] and state["async"] == contact_move and state["polls"] >= 2:
            return [0.0, 0.0, -6.0, 0, 0, 0]
        return [0.0, 0.0, 0.0, 0, 0, 0]

    def stop():
        log.append(("stop",))
        state["moving"] = False

    m.get_tool_force = force
    m.stop_motion = stop
    m.get_current_tool_flange_position = lambda: [0, 0, 0, 0, 0, joints[5] + 20.0]
    return m, log


def moves_of(log, kind="amovel"):
    return [e[1] for e in log if e[0] == kind]


def at(z, deg=90.0, dx_px=0.0, dy_px=0.0):
    """TCP 축 위(또는 px 만큼 벗어난) 손잡이, 윗면까지 z mm, 영상 각도 deg (90° = 손가락과 수직)."""
    return (320.0 + dx_px, 240.0 + dy_px, deg, z)


def test_cap_open_sequence(monkeypatch):
    monkeypatch.setattr(rm, "CAP_SERVO_SETTLE_TIME", 0.123)
    m, log = make_motion()
    # 85 → 70 → 55 → 40mm 로 15mm 씩 멈춰 재며 다가가고, 40mm 에서 다시 재서 맞으면 손잡이 중앙까지 들어간다
    m.cap_vision = FakeVision([at(85), at(70), at(55), at(40)])
    waits = []
    m._wait = waits.append
    m.cap_open()
    moves = moves_of(log)
    assert [mv[2] for mv in moves[:3]] == pytest.approx([15.0, 15.0, 15.0])
    assert waits.count(0.123) == 3  # 이동할 때마다 멈춰 기다린 뒤 잰다
    assert moves[3][:3] == pytest.approx([0, 0, 40.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM])  # 윗면을 지나 캡 면에 닿을 때까지 (최대 +25mm)
    assert [e[2] for e in log if e[0] == "amovel"][3] == rm.CAP_FINAL_APPROACH_VELOCITY  # 천천히
    assert moves[4][5] == rm.CAP_UNSCREW_DEG  # 순응 제어 중 잡고 -90
    assert moves_of(log, "movel")[-1][2] == -rm.CAP_RETRACT_DISTANCE  # -z 로 빼기
    assert all(mv[3] == 0 and mv[4] == 0 for mv in moves)  # 기울기(rx, ry)는 그대로
    order = [e[0] if e[0] != "do" else e[:3] for e in COMPLIANCE_LOG]
    on = order.index("compliance_on")
    assert order[on + 1] == ("do", 1, 1)  # 순응 켜기 → 닫기 → 순응 끄기
    assert order.index("compliance_off") > on + 1


def test_contact_during_camera_approach_stops_and_grips():
    m, log = make_motion(contact_move=1)  # 두 번째 전진 중 5N 이상
    m.cap_vision = FakeVision([at(85), at(70)])
    m.cap_open()
    assert ("stop",) in log
    moves = moves_of(log)
    assert moves[2][5] == rm.CAP_UNSCREW_DEG  # 남은 접근 없이 바로 잡고 돌림
    assert log.index(("stop",)) < log.index(("do", 1, 1))


def test_contact_during_final_approach_stops_and_grips():
    m, log = make_motion(contact_move=0)
    m.cap_vision = FakeVision([at(40)])
    m.cap_open()
    stop = log.index(("stop",))
    backoff = next(i for i, e in enumerate(log) if e[0] == "movel" and e[1][2] == -rm.CAP_CONTACT_BACKOFF_MM)
    assert stop < backoff < log.index(("do", 1, 1))  # 캡 면에 닿으면 멈추고 → CAP_CONTACT_BACKOFF_MM 만큼 물러나서 → 잡는다


def test_force_limit_is_5n_for_cap_open():
    assert rm.CAP_OPEN_CONTACT_FORCE_N == 5.0


def test_rz_turns_computed_direction():
    m, log = make_motion()
    # 영상 각도 80° → 계산 rz -10° 그대로 돌린다 (실물 확인: CAP_SERVO_RZ_SIGN = +1)
    m.cap_vision = FakeVision([at(40, deg=80.0), at(40)])
    m.cap_open()
    assert rm.CAP_SERVO_RZ_SIGN == 1.0
    assert moves_of(log)[0][5] == pytest.approx(-10.0)


def test_lost_after_turning_flips_to_side_where_camera_sees_cap():
    m, log = make_motion()
    # 계산 rz -15°(각도 75°)로 돌린 뒤 캡을 놓침 → 같은 손가락 각도인 반대쪽(+180°)으로 돌리고 다시 잰다
    m.cap_vision = FakeVision([at(70, deg=75.0), cv.CapVisionError("hidden"), at(55), at(40)])
    m.cap_open()
    rotations = [mv[5] for mv in moves_of(log, "movel")]
    assert rotations[0] == pytest.approx(180.0)
    assert moves_of(log)[0][5] == pytest.approx(-15.0)
    assert [mv[2] for mv in moves_of(log)[1:3]] == pytest.approx([15.0, 40.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM])


def test_rz_damped_and_limited():
    m, log = make_motion()
    # 두 번째 측정 -60°(각도 30°)는 절반 -30° 를 20° 로 제한, 세 번째 -10°(각도 80°)는 절반 -5°
    m.cap_vision = FakeVision([at(70), at(55, deg=30.0), at(40, deg=80.0), at(40)])
    m.cap_open()
    moves = moves_of(log)
    assert moves[1][5] == pytest.approx(-rm.CAP_SERVO_RZ_MAX_STEP_DEG)
    assert moves[2][5] == pytest.approx(-5.0)


def test_stops_when_rz_error_keeps_growing():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(100, deg=85.0), at(85, deg=75.0), at(70, deg=60.0)])  # -5 → -15 → -30
    with pytest.raises(RuntimeError, match="CAP_SERVO_RZ_SIGN"):
        m.cap_open()
    assert ("do", 1, 1) not in log


def test_corrects_sideways_while_approaching():
    m, log = make_motion()
    # 오른쪽 60px, 아래 30px, 깊이 55mm, fx=600 → TCP x +5.5mm, y +2.75mm
    m.cap_vision = FakeVision([at(55, dx_px=60, dy_px=30), at(40)])
    m.cap_open()
    assert moves_of(log)[0][:3] == pytest.approx([5.5, 2.75, 15.0])


def test_re_measures_in_place_at_stop_distance():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(40, dx_px=4 * 600 / 40), at(40)])
    m.cap_open()
    moves = moves_of(log)
    assert moves[0][:3] == pytest.approx([4.0, 0.0, 0.0])  # 제자리 옆 보정
    assert moves[1][:3] == pytest.approx([0, 0, 40.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM])  # 다시 재서 맞음 → 중앙까지


def test_grip_trim_is_added(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_TRIM_MM", (2.0, -3.0))
    m, log = make_motion()
    m.cap_vision = FakeVision([at(40)] * 3)  # 가짜는 안 움직이니 매번 같은 값
    m.cap_open()
    trims = [mv for mv in moves_of(log) if mv[:2] == pytest.approx([2.0, -3.0])]
    assert len(trims) == rm.CAP_SERVO_FINAL_CHECKS + 1  # 재측정 횟수 제한


def test_camera_lost_close_up_continues_with_last_distance():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(70), cv.CapVisionError("hidden")])
    m.cap_open()
    moves = moves_of(log)
    assert moves[0][2] == pytest.approx(15.0)
    assert moves[1][2] == pytest.approx(55.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM)  # 마지막 예측 55mm 로 이어감


def test_cap_open_stops_when_handle_not_found():
    m, log = make_motion()
    m.cap_vision = FakeVision([cv.CapVisionError("not found")])
    with pytest.raises(cv.CapVisionError):
        m.cap_open()
    assert moves_of(log) == []  # 처음부터 못 찾으면 움직이지 않는다
    assert ("do", 1, 1) not in COMPLIANCE_LOG


def test_cap_open_without_vision():
    m, _ = make_motion()
    with pytest.raises(NotImplementedError):
        m.cap_open()


def test_cap_close_sequence():
    m, log = make_motion(contact_move=0)
    m.cap_close()
    moves = moves_of(log)
    assert rm.CAP_CLOSE_TCP_TO_CAP_MM <= rm.CAP_SLOW_ZONE_MM  # 닫기는 빠른 구간 없음
    assert moves[0][:3] == [0.0, 0.0, rm.CAP_CONTACT_SEARCH_DISTANCE]  # +z 접촉 탐색
    assert moves[1][5] == -rm.CAP_UNSCREW_DEG  # cap_open 의 반대 방향으로 돌려 잠금
    assert moves_of(log, "movel")[-1][2] == -rm.CAP_RETRACT_DISTANCE  # 놓은 뒤 -z 후퇴
    order = [e[0] if e[0] != "do" else e[:3] for e in COMPLIANCE_LOG]
    on = order.index("compliance_on")
    assert order[on + 1] == ("do", 1, 0)  # 순응 켜기 → 그리퍼 열기(캡 놓기) → 순응 끄기
    assert order.index("compliance_off") > on + 1
    assert ("do", 1, 1) not in COMPLIANCE_LOG


def test_cap_close_without_contact_does_not_release():
    m, log = make_motion()
    with pytest.raises(RuntimeError, match="No contact"):
        m.cap_close()
    assert ("do", 1, 0) not in log


def test_cap_close_rotate_failure_keeps_grip():
    m, log = make_motion(contact_move=0)
    real_wait = m.wait_for_motion

    def boom(*a, **k):
        if ("compliance_on", rm.CAP_COMPLIANCE_STIFFNESS) in COMPLIANCE_LOG:  # 접촉 뒤 회전 대기에서만 실패
            raise RuntimeError("rotate failed")
        return real_wait(*a, **k)

    m.wait_for_motion = boom
    with pytest.raises(RuntimeError, match="rotate failed"):
        m.cap_close()
    assert ("do", 1, 0) not in COMPLIANCE_LOG  # 돌리다 실패하면 캡을 놓지 않는다
    assert ("compliance_off",) in COMPLIANCE_LOG


def test_handle_point_accounts_for_camera_offset_from_tcp():
    # 카메라가 TCP 보다 +x 로 40mm 떨어져 있고 손잡이는 카메라 광축 정중앙(정면)에 있다.
    # 그러면 손잡이는 TCP 기준 x +40mm 에 있다 (TCP 를 +40mm 옮겨야 그리퍼 사이에 온다).
    intr = (600.0, 600.0, 320.0, 240.0)
    flange_to_camera = np.eye(4)
    flange_to_camera[0, 3] = 40.0
    pose = np.eye(4)  # TCP = 플랜지
    p = cv.handle_point_in_tcp(320.0, 240.0, intr, 150.0, flange_to_camera, pose, pose)
    assert p == pytest.approx([40.0, 0.0, 150.0])


def test_bar_axis_3d_tilted_face():
    # 깊이가 오른쪽으로 갈수록 깊어지는(기울어진) 면 위의 가로 바 → 3D 방향은 x 와 z 성분을 같이 가진다
    intr = (600.0, 600.0, 320.0, 240.0)
    depth = np.tile(np.linspace(200, 300, 640), (480, 1)).astype(np.uint16)
    axis = cv.bar_axis_3d(320.0, 240.0, 0.0, 200.0, depth, intr)
    assert axis[1] == pytest.approx(0.0, abs=1e-6)
    assert axis[0] > 0 and axis[2] > 0
    flat = cv.bar_axis_3d(320.0, 240.0, 90.0, 100.0, np.full((480, 640), 250, np.uint16), intr)
    assert flat == pytest.approx([0.0, 1.0, 0.0], abs=1e-6)


def test_both_sides_bias_is_removed(monkeypatch):
    monkeypatch.setattr(rm, "CAP_VIEW_BOTH_SIDES", True)
    m, log = make_motion()
    # 한쪽 (0, 0), 180° 돌린 반대편 (-16.2, -27.8) → 편향 (-8.1, -13.9). 반대편 실제 위치 = (-8.1, -13.9)
    px = lambda mm, z: mm * 600 / z
    m.cap_vision = FakeVision([at(60), at(60, dx_px=px(-16.2, 60), dy_px=px(-27.8, 60)),
                               at(60, dx_px=px(-16.2, 60), dy_px=px(-27.8, 60)),
                               # 옮긴 뒤 실제 (0, 0) → 카메라는 편향만큼 보인다
                               at(45, dx_px=px(-8.1, 45), dy_px=px(-13.9, 45)),
                               at(40, dx_px=px(-8.1, 40), dy_px=px(-13.9, 40))])
    m.cap_open()
    assert m.cap_camera_bias_mm == pytest.approx((-8.1, -13.9))
    flips = [e[1] for e in log if e[0] == "movej"]
    assert flips[0][5] == pytest.approx(160.0)  # J6 -20 → +160 (0° 쪽으로 돌기)
    first = moves_of(log)[0]
    assert first[:2] == pytest.approx([-8.1, -13.9])  # 반대편에서 편향을 뺀 실제 위치로 옮긴다


def test_both_sides_bias_too_large_stops(monkeypatch):
    monkeypatch.setattr(rm, "CAP_VIEW_BOTH_SIDES", True)
    m, log = make_motion()
    m.cap_vision = FakeVision([at(60), at(60, dx_px=800.0)])  # 반대편 +800px → x +80mm → 편향 40mm > 30mm
    with pytest.raises(RuntimeError, match="too large"):
        m.cap_open()
    assert moves_of(log) == []


class SideVision(FakeVision):
    """카메라가 TCP 에서 +y 로 80mm 옆에 달린 가짜 (B쪽 판단용)."""

    def flange_to_camera_pose(self):
        pose = np.eye(4)
        pose[1, 3] = 80.0
        return pose


def side_at(z, deg=90.0, x_mm=0.0, y_mm=0.0):
    """SideVision 에서 손잡이가 TCP 기준 (x_mm, y_mm) 에 있을 때의 측정값."""
    return (320.0 + x_mm * 600 / z, 240.0 + (y_mm - 80.0) * 600 / z, deg, z)


def test_turns_so_camera_ends_on_b_side(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    monkeypatch.setattr(rm, "CAP_CAMERA_SIDE_BASE", (-1.0, 0.0, 0.0))  # B쪽 = 베이스 -x
    m, log = make_motion()
    # 손잡이 각도 30° → 손가락 수직 회전 -60° 또는 +120°. 지금 툴 rz 0°(J6 -20), 카메라는 +y.
    # -60° 돌면 카메라 방향 (sin60, cos60) → x +0.87 / +120° 돌면 (-sin120 ...) → x -0.87 → B쪽(-x)은 +120°
    m.cap_vision = SideVision([side_at(60, deg=30.0), side_at(60), side_at(40)])
    m.cap_open()
    kinds = [e[0] if e[0] != "do" else e[:3] for e in log]
    turn = kinds.index("movej")
    assert log[turn][1][5] == pytest.approx(-20.0 + 120.0)
    assert ("do", 1, 1) in kinds[:turn]  # 돌기 전에 손가락을 오므리고
    assert kinds.index(("do", 1, 0), turn) < kinds.index("amovel")  # 돈 뒤, 다가가기 전에 연다


def test_turns_short_way_when_that_puts_camera_on_b_side(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    monkeypatch.setattr(rm, "CAP_CAMERA_SIDE_BASE", (1.0, 0.0, 0.0))
    m, log = make_motion()
    m.cap_vision = SideVision([side_at(60, deg=30.0), side_at(60), side_at(40)])
    m.cap_open()
    assert [e[1][5] for e in log if e[0] == "movej"] == pytest.approx([-20.0 - 60.0])


def test_centers_on_handle_before_turning(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    m, log = make_motion()
    # 손잡이가 TCP 축에서 (+30, -15)mm 떨어져 있음 → 먼저 옮긴 뒤 돈다
    m.cap_vision = SideVision([side_at(100, deg=30.0, x_mm=30.0, y_mm=-15.0), side_at(100), side_at(40)])
    m.cap_open()
    kinds = [e[0] for e in log]
    center = kinds.index("amovel")
    assert log[center][1][:3] == pytest.approx([30.0, -15.0, 0.0])
    assert center < kinds.index("movej")  # 옮긴 다음에 돈다


def test_turns_to_other_side_when_cap_not_visible_after_turning(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    monkeypatch.setattr(rm, "CAP_CAMERA_SIDE_BASE", (-1.0, 0.0, 0.0))
    m, log = make_motion()
    m.cap_vision = SideVision([side_at(60, deg=30.0), cv.CapVisionError("hidden"), side_at(40)])
    m.cap_open()
    j6 = [e[1][5] for e in log if e[0] == "movej"]
    assert j6 == pytest.approx([100.0, -80.0])  # +120° 돌았다가 안 보여서 180° 반대 (손가락 각도는 같음)
    assert ("do", 1, 1) in log


def test_tries_other_side_when_not_visible_at_start(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    m, log = make_motion()
    m.cap_vision = FakeVision([cv.CapVisionError("not on A"), at(40)])
    m.cap_open()
    assert [e[1][5] for e in log if e[0] == "movej"] == pytest.approx([160.0])


def test_first_rotation_is_not_limited():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(55, deg=10.0), at(40)])  # 계산 rz -80° → 20° 제한 없이 한 번에 돈다
    m.cap_open()
    assert moves_of(log)[0][5] == pytest.approx(-80.0)


def test_hand_eye_file_is_loaded():
    path = cv.find_hand_eye_file()
    assert path is not None and path.name == "camera_hand_eye.yaml"
    pose = cv.load_hand_eye(path)
    assert pose[:3, :3] @ pose[:3, :3].T == pytest.approx(np.eye(3), abs=1e-5)
    assert np.linalg.norm(pose[:3, 3]) == pytest.approx(math.dist((0, 0, 0), (31.1, 77.9, 23.6)), abs=1.0)


# --- 캡 박스 먼저 (손잡이가 가려질 때) ---

def box_at(z, dx_px=0.0, dy_px=0.0):
    """TCP 축 위(또는 px 만큼 벗어난) 캡 박스 중심, 깊이 z mm."""
    return (320.0 + dx_px, 240.0 + dy_px, z)


def test_centers_on_cap_box_before_looking_for_handle():
    m, log = make_motion()
    # 캡 박스가 오른쪽 60px (깊이 120mm, fx 600 → TCP x +12mm) → 먼저 옆으로 옮기고, 다시 재서 맞으면 손잡이로
    m.cap_vision = FakeVision([at(40)], boxes=[box_at(120, dx_px=60), box_at(120)])
    m.cap_open()
    moves = moves_of(log)
    assert moves[0][:3] == pytest.approx([12.0, 0.0, 0.0])  # 캡 박스로 옆 보정만 (전진 없음)
    assert moves[0][5] == 0.0
    assert moves[1][:3] == pytest.approx([0, 0, 40.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM])


def test_handle_hidden_uses_cap_box_to_approach_then_finds_handle():
    m, log = make_motion()
    # 시작: 박스 맞음. 손잡이를 재 rz 맞춤 → 다음엔 손잡이가 가려짐 → 캡 박스로 옆 보정 + 15mm 전진 → 손잡이 다시 보임
    m.cap_vision = FakeVision(
        [at(85, deg=80.0), cv.CapVisionError("hidden"), at(40)],
        boxes=[box_at(85), box_at(70, dx_px=600 * 3 / 70)],
    )
    m.cap_open()
    moves = moves_of(log)
    assert moves[0][5] == pytest.approx(-10.0)  # 손잡이로 rz 맞춤
    assert moves[1][:3] == pytest.approx([3.0, 0.0, 15.0])  # 캡 박스로 옆 보정 + 전진
    assert moves[1][5] == 0.0  # 캡 박스로는 돌리지 않는다
    assert ("movel", [0.0, 0.0, 0.0, 0.0, 0.0, 180.0], rm.CAP_ROTATE_VELOCITY) not in log  # 180° 뒤집지 않음


def test_cap_box_only_without_handle_angle_does_not_grip():
    m, log = make_motion()
    # 손잡이를 한 번도 못 보고 캡 박스만으로 멈춤 거리까지 오면 손가락 각도를 모르니 잡지 않는다
    m.cap_vision = FakeVision(
        [cv.CapVisionError("hidden")] * 4,
        boxes=[box_at(70), box_at(70), box_at(55), box_at(40)],
    )
    with pytest.raises(RuntimeError, match="handle angle was never measured"):
        m.cap_open()
    assert ("do", 1, 1) not in log


def test_stays_on_b_side_when_only_cap_box_visible(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    monkeypatch.setattr(rm, "CAP_CAMERA_SIDE_BASE", (-1.0, 0.0, 0.0))
    m, log = make_motion()
    # 시작 캡 박스 X → A쪽 손잡이로 +120° 돌림 → B쪽에서 손잡이는 가려짐, 캡 박스는 보임 → B쪽에 머물러 캡 박스로 접근
    m.cap_vision = SideVision(
        [side_at(60, deg=30.0), cv.CapVisionError("hidden"), cv.CapVisionError("hidden"), side_at(40)],
        boxes=[cv.CapVisionError("door"), (320.0, 240.0 - 80.0 * 600 / 60, 60.0),
               (320.0, 240.0 - 80.0 * 600 / 60, 55.0)],
    )
    m.cap_open()
    assert [e[1][5] for e in log if e[0] == "movej"] == pytest.approx([100.0])  # A쪽으로 되돌아가지 않음


# --- 잡기 확인 (RG2) ---

class FakeRG2:
    def __init__(self, states):
        from robo_shot_bridge.rg2_feedback import RG2State
        self.states = [RG2State(w, w + 10.0, s) for w, s in states]

    def read(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


def test_not_gripped_opens_and_does_not_unscrew(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    m, log = make_motion()
    m.rg2 = FakeRG2([(0.7, 0)])  # 빈손으로 닫힘
    m.cap_vision = FakeVision([at(40)])
    with pytest.raises(RuntimeError, match="not gripped"):
        m.cap_open()
    assert all(mv[5] != rm.CAP_UNSCREW_DEG for mv in moves_of(log))
    assert [e for e in log if e[0] == "do"][-2:] == [("do", 1, 0), ("do", 2, 1)]  # 다시 연다
    assert COMPLIANCE_LOG[-1] == ("compliance_off",)


def test_gripped_unscrews_after_fingers_stop(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    m, log = make_motion()
    busy, grip = 1, 2
    m.rg2 = FakeRG2([(20.0, busy), (12.0, grip)])  # 움직이는 중 → 손잡이에 막혀 멈춤
    m.cap_vision = FakeVision([at(40)])
    m.cap_open()
    assert any(mv[5] == rm.CAP_UNSCREW_DEG for mv in moves_of(log))


# --- TCP 자동 전환 ---

def tcp_motion(current):
    """TCP 가 current 인 가짜 로봇. set_tcp 는 기록만 하고 바로 바뀐 것으로 한다."""
    m, log = make_motion()
    tcp = {"name": current}
    m.get_current_tcp_name = lambda: tcp["name"]

    def set_tcp(name):
        log.append(("set_tcp", name))
        tcp["name"] = name

    m.set_tcp = set_tcp
    return m, log, tcp


@pytest.mark.parametrize("current", ["", "SomethingElse"])
def test_gripper_step_selects_gripper_tcp(current):
    m, log, tcp = tcp_motion(current)
    m.cap_vision = FakeVision([at(40)])
    m.cap_open()
    assert log[0] == ("set_tcp", rm.GRIPPER_TCP)  # 움직이기 전에 바꾼다
    assert tcp["name"] == rm.GRIPPER_TCP


def test_gripper_step_does_not_leave_pump_tcp():
    m, log, tcp = tcp_motion(rm.PUMP_TCP)
    m.cap_vision = FakeVision([at(40)])
    with pytest.raises(RuntimeError, match="pump may still be held"):
        m.cap_open()
    assert tcp["name"] == rm.PUMP_TCP and moves_of(log) == []


def test_pump_pick_switches_only_after_confirmed_grip():
    m, log, tcp = tcp_motion(rm.GRIPPER_TCP)
    m._pump_pick_motion = lambda: None
    m.rg2 = FakeRG2([(0.7, 0)])  # 못 잡음
    with pytest.raises(RuntimeError, match="Pump not gripped"):
        m.pump_pick()
    assert tcp["name"] == rm.GRIPPER_TCP
    m.rg2 = FakeRG2([(25.0, 2)])  # 잡음
    m.pump_pick()
    assert tcp["name"] == rm.PUMP_TCP


def test_pump_fuel_requires_pump_tcp_and_does_not_switch():
    m, log, tcp = tcp_motion(rm.GRIPPER_TCP)
    with pytest.raises(RuntimeError, match="not 'Pump'"):
        m.pump_fuel()
    assert ("set_tcp", rm.PUMP_TCP) not in log
    m, log, tcp = tcp_motion(rm.PUMP_TCP)
    with pytest.raises(NotImplementedError):
        m.pump_fuel()
    assert moves_of(log, "movel") == []  # 그리퍼 기준 COVER_START 로 가지 않는다


def test_pump_place_switches_back_only_after_confirmed_release():
    m, log, tcp = tcp_motion(rm.PUMP_TCP)
    m._pump_place_motion = lambda: None
    m.rg2 = FakeRG2([(25.0, 2)])  # 아직 쥐고 있음
    with pytest.raises(RuntimeError, match="release not confirmed"):
        m.pump_place()
    assert tcp["name"] == rm.PUMP_TCP
    m.rg2 = FakeRG2([(60.0, 0)])  # 놓음
    m.pump_place()
    assert tcp["name"] == rm.GRIPPER_TCP


def test_pump_place_requires_pump_tcp():
    m, log, tcp = tcp_motion(rm.GRIPPER_TCP)
    m._pump_place_motion = lambda: pytest.fail("must not move")
    with pytest.raises(RuntimeError, match="not 'Pump'"):
        m.pump_place()


# --- cap_store ---

def test_matrix_to_zyz_pose_round_trip():
    for pose in ([561.68, 23.53, 118.35, 11.93, 125.77, 81.05], [624.63, 25.66, 144.81, 88.33, 99.42, 100.37],
                 [0, 0, 0, -120.0, 45.0, 170.0]):
        back = cv.matrix_to_zyz_pose(cv.zyz_pose_to_matrix(pose))
        assert cv.zyz_pose_to_matrix(back) == pytest.approx(cv.zyz_pose_to_matrix(pose), abs=1e-6)


def test_cap_store_view_pose_matches_saved_joints():
    from robo_shot_bridge import poses
    assert len(poses.CAP_STORE_VIEW_J) == 6 and len(poses.CAP_STORE_VIEW) == 6


def test_move_to_cap_store_view_lifts_turns_then_descends():
    from robo_shot_bridge import poses
    robot = object.__new__(rm.DoosanMotion)
    start = list(poses.COVER_START)
    robot.get_current_cartesian_position = lambda: list(start)
    robot._wait = lambda t: None
    moves = []
    robot.move_task_position = lambda pose, v, a: moves.append(list(pose))
    robot.move_to_cap_store_view()
    assert moves[0] == start[:2] + [start[2] + rm.CAP_STORE_LIFT_MM] + start[3:]  # 방향 그대로 위로
    assert moves[1] == moves[0][:3] + list(poses.CAP_STORE_VIEW[3:])  # 제자리 회전
    assert moves[2] == list(poses.CAP_STORE_VIEW)  # 고정 자세로 하강
    assert len(moves) == 3


def test_enter_cap_holder_turns_short_then_goes_straight_in():
    from robo_shot_bridge import poses
    robot = object.__new__(rm.DoosanMotion)
    moves = []
    robot.move_task_position = lambda pose, v, a: moves.append(("abs", list(pose)))
    robot.move_tool_watching_force = lambda inc, v, a, f: moves.append(("tool", list(inc))) or False
    robot.enter_cap_holder()
    assert [kind for kind, _ in moves] == ["abs", "tool"]
    entry = cv.zyz_pose_to_matrix(moves[0][1])
    holder = cv.zyz_pose_to_matrix(poses.CAP_STORE_HOLDER)
    assert entry[:3, :3] == pytest.approx(holder[:3, :3], abs=1e-9)  # 같은 기울기
    assert entry[:3, 3] + holder[:3, 2] * rm.CAP_STORE_ENTER_MM == pytest.approx(holder[:3, 3], abs=1e-6)
    assert moves[1][1] == [0.0, 0.0, rm.CAP_STORE_ENTER_MM, 0.0, 0.0, 0.0]
