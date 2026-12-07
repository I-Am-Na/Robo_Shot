import math
import sys
import types

import numpy as np
import pytest

from robo_shot_bridge import cap_vision as cv
from robo_shot_bridge import poses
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
    monkeypatch.setattr(rm, "FORCE_LOG_DIR", None)  # 시험이 홈 폴더에 로그를 남기지 않게. 로그는 따로 시험
    monkeypatch.setattr(rm, "FORCE_BASELINE_SAMPLES", 2)
    monkeypatch.setattr(rm, "FORCE_SAMPLE_INTERVAL", 0.0)
    # 출발 구간(판정 제외)은 따로 시험. 여기서는 첫 읽기를 바로 기준으로 삼는다 (예전 동작)
    monkeypatch.setattr(rm, "WATCH_SETTLE_MM", 0.0)
    monkeypatch.setattr(rm, "WATCH_TARE_S", 0.0)
    monkeypatch.setattr(rm, "CAP_OPEN_USE_FORCE", True)  # 시험은 힘 감지 경로 기준. 꺼져 있으면 가짜 이동이 안 끝나 멈춘다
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
    m.select_cap_tcp = lambda: log.append(("select_cap_tcp",))  # 실제 TCP 전환은 따로 시험
    m.move_to_tilted_cap_start = lambda: None  # IK 가 필요한 시작 자세 이동은 따로 시험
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
    m.cap_open_old()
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
    m.cap_open_old()
    assert ("stop",) in log
    moves = moves_of(log)
    assert moves[2][5] == rm.CAP_UNSCREW_DEG  # 남은 접근 없이 바로 잡고 돌림
    assert log.index(("stop",)) < log.index(("do", 1, 1))


def test_contact_during_final_approach_stops_and_grips():
    m, log = make_motion(contact_move=0)
    m.cap_vision = FakeVision([at(40)])
    m.cap_open_old()
    stop = log.index(("stop",))
    backoff = next(i for i, e in enumerate(log) if e[0] == "movel" and e[1][2] == -rm.CAP_CONTACT_BACKOFF_MM)
    assert stop < backoff < log.index(("do", 1, 1))  # 캡 면에 닿으면 멈추고 → CAP_CONTACT_BACKOFF_MM 만큼 물러나서 → 잡는다


def test_force_limit_is_5n_for_cap_open():
    assert rm.CAP_OPEN_CONTACT_FORCE_N == 5.0


def test_rz_turns_computed_direction():
    m, log = make_motion()
    # 영상 각도 80° → 계산 rz -10° 그대로 돌린다 (실물 확인: CAP_SERVO_RZ_SIGN = +1)
    m.cap_vision = FakeVision([at(40, deg=80.0), at(40)])
    m.cap_open_old()
    assert rm.CAP_SERVO_RZ_SIGN == 1.0
    assert moves_of(log)[0][5] == pytest.approx(-10.0)


def test_lost_after_turning_flips_to_side_where_camera_sees_cap():
    m, log = make_motion()
    # 계산 rz -15°(각도 75°)로 돌린 뒤 캡을 놓침 → 같은 손가락 각도인 반대쪽(+180°)으로 돌리고 다시 잰다
    m.cap_vision = FakeVision([at(70, deg=75.0), cv.CapVisionError("hidden"), at(55), at(40)])
    m.cap_open_old()
    rotations = [mv[5] for mv in moves_of(log, "movel")]
    assert rotations[0] == pytest.approx(180.0)
    assert moves_of(log)[0][5] == pytest.approx(-15.0)
    assert [mv[2] for mv in moves_of(log)[1:3]] == pytest.approx([15.0, 40.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM])


def test_rz_damped_and_limited():
    m, log = make_motion()
    # 두 번째 측정 -60°(각도 30°)는 절반 -30° 를 20° 로 제한, 세 번째 -10°(각도 80°)는 절반 -5°
    m.cap_vision = FakeVision([at(70), at(55, deg=30.0), at(40, deg=80.0), at(40)])
    m.cap_open_old()
    moves = moves_of(log)
    assert moves[1][5] == pytest.approx(-rm.CAP_SERVO_RZ_MAX_STEP_DEG)
    assert moves[2][5] == pytest.approx(-5.0)


def test_stops_when_rz_error_keeps_growing():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(100, deg=85.0), at(85, deg=75.0), at(70, deg=60.0)])  # -5 → -15 → -30
    with pytest.raises(RuntimeError, match="CAP_SERVO_RZ_SIGN"):
        m.cap_open_old()
    assert ("do", 1, 1) not in log


def test_corrects_sideways_while_approaching():
    m, log = make_motion()
    # 오른쪽 60px, 아래 30px, 깊이 55mm, fx=600 → TCP x +5.5mm, y +2.75mm
    m.cap_vision = FakeVision([at(55, dx_px=60, dy_px=30), at(40)])
    m.cap_open_old()
    assert moves_of(log)[0][:3] == pytest.approx([5.5, 2.75, 15.0])


def test_re_measures_in_place_at_stop_distance():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(40, dx_px=4 * 600 / 40), at(40)])
    m.cap_open_old()
    moves = moves_of(log)
    assert moves[0][:3] == pytest.approx([4.0, 0.0, 0.0])  # 제자리 옆 보정
    assert moves[1][:3] == pytest.approx([0, 0, 40.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM])  # 다시 재서 맞음 → 중앙까지


def test_grip_trim_is_added(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_TRIM_MM", (2.0, -3.0))
    m, log = make_motion()
    m.cap_vision = FakeVision([at(40)] * 3)  # 가짜는 안 움직이니 매번 같은 값
    m.cap_open_old()
    trims = [mv for mv in moves_of(log) if mv[:2] == pytest.approx([2.0, -3.0])]
    assert len(trims) == rm.CAP_SERVO_FINAL_CHECKS + 1  # 재측정 횟수 제한


def test_camera_lost_close_up_continues_with_last_distance():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(70), cv.CapVisionError("hidden")])
    m.cap_open_old()
    moves = moves_of(log)
    assert moves[0][2] == pytest.approx(15.0)
    assert moves[1][2] == pytest.approx(55.0 + rm.CAP_GRIP_MAX_PAST_TOP_MM)  # 마지막 예측 55mm 로 이어감


def test_cap_open_stops_when_handle_not_found():
    m, log = make_motion()
    m.cap_vision = FakeVision([cv.CapVisionError("not found")])
    with pytest.raises(cv.CapVisionError):
        m.cap_open_old()
    assert moves_of(log) == []  # 처음부터 못 찾으면 움직이지 않는다
    assert ("do", 1, 1) not in COMPLIANCE_LOG


def test_cap_open_without_vision():
    m, _ = make_motion()
    with pytest.raises(NotImplementedError):
        m.cap_open_old()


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
    m.cap_open_old()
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
        m.cap_open_old()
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
    m.cap_open_old()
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
    m.cap_open_old()
    assert [e[1][5] for e in log if e[0] == "movej"] == pytest.approx([-20.0 - 60.0])


def test_centers_on_handle_before_turning(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    m, log = make_motion()
    # 손잡이가 TCP 축에서 (+30, -15)mm 떨어져 있음 → 먼저 옮긴 뒤 돈다
    m.cap_vision = SideVision([side_at(100, deg=30.0, x_mm=30.0, y_mm=-15.0), side_at(100), side_at(40)])
    m.cap_open_old()
    kinds = [e[0] for e in log]
    center = kinds.index("amovel")
    assert log[center][1][:3] == pytest.approx([30.0, -15.0, 0.0])
    assert center < kinds.index("movej")  # 옮긴 다음에 돈다


def test_turns_to_other_side_when_cap_not_visible_after_turning(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    monkeypatch.setattr(rm, "CAP_CAMERA_SIDE_BASE", (-1.0, 0.0, 0.0))
    m, log = make_motion()
    m.cap_vision = SideVision([side_at(60, deg=30.0), cv.CapVisionError("hidden"), side_at(40)])
    m.cap_open_old()
    j6 = [e[1][5] for e in log if e[0] == "movej"]
    assert j6 == pytest.approx([100.0, -80.0])  # +120° 돌았다가 안 보여서 180° 반대 (손가락 각도는 같음)
    assert ("do", 1, 1) in log


def test_tries_other_side_when_not_visible_at_start(monkeypatch):
    monkeypatch.setattr(rm, "CAP_ALIGN_FROM_FLIPPED_SIDE", True)
    m, log = make_motion()
    m.cap_vision = FakeVision([cv.CapVisionError("not on A"), at(40)])
    m.cap_open_old()
    assert [e[1][5] for e in log if e[0] == "movej"] == pytest.approx([160.0])


def test_first_rotation_is_not_limited():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(55, deg=10.0), at(40)])  # 계산 rz -80° → 20° 제한 없이 한 번에 돈다
    m.cap_open_old()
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
    m.cap_open_old()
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
    m.cap_open_old()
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
        m.cap_open_old()
    assert ("do", 1, 1) not in log


def test_lost_everything_without_handle_angle_does_not_go_in():
    m, log = make_motion()
    # 손잡이를 한 번도 못 보고 캡 박스로만 접근하다 캡 박스까지 놓치면 (2026-12-03 실측) 남은 거리로 들어가지 않는다
    m.cap_vision = FakeVision([cv.CapVisionError("hidden")] * 4, boxes=[box_at(70), box_at(70)])
    with pytest.raises(RuntimeError, match="handle angle was never measured"):
        m.cap_open_old()
    assert all(mv[2] <= 15.0 for mv in moves_of(log))  # 마지막 진입(남은 거리 + 25mm)을 하지 않았다
    assert ("do", 1, 1) not in log


def test_cover_end_near_wrist_singularity_moves_to_tilted_start():
    m, _ = make_motion()
    end = [7.23, 1.18, 122.48, 59.31, 4.32, 19.11]  # 2026-12-03 실측: J5 4.3° 에서 접촉을 못 느낌
    m.cover_open_end_joints = list(end)
    m.get_current_joint_positions = lambda: list(end)
    assert m.starts_at_cover_open_end() is False
    assert m.cover_open_end_joints is None


def test_cover_end_away_from_singularity_stays():
    m, _ = make_motion()
    end = [7.23, 1.18, 122.48, 59.31, 30.0, 19.11]
    m.cover_open_end_joints = list(end)
    m.get_current_joint_positions = lambda: list(end)
    assert m.starts_at_cover_open_end() is True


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
    m.cap_open_old()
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
        m.cap_open_old()
    assert all(mv[5] != rm.CAP_UNSCREW_DEG for mv in moves_of(log))
    assert [e for e in log if e[0] == "do"][-2:] == [("do", 1, 0), ("do", 2, 1)]  # 다시 연다
    assert COMPLIANCE_LOG[-1] == ("compliance_off",)


def test_gripped_unscrews_after_fingers_stop(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    m, log = make_motion()
    busy, grip = 1, 2
    m.rg2 = FakeRG2([(20.0, busy), (12.0, grip)])  # 움직이는 중 → 손잡이에 막혀 멈춤
    m.cap_vision = FakeVision([at(40)])
    m.cap_open_old()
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
    m.cap_open_old()
    assert log[0] == ("set_tcp", rm.GRIPPER_TCP)  # 움직이기 전에 바꾼다
    assert tcp["name"] == rm.GRIPPER_TCP


def test_gripper_step_does_not_leave_pump_tcp():
    m, log, tcp = tcp_motion(rm.PUMP_TCP)
    m.cap_vision = FakeVision([at(40)])
    with pytest.raises(RuntimeError, match="pump may still be held"):
        m.cap_open_old()
    assert tcp["name"] == rm.PUMP_TCP and moves_of(log) == []


def test_pump_pick_switches_only_after_confirmed_grip():
    m, log, tcp = tcp_motion(rm.GRIPPER_TCP)
    m._pump_pick_motion = lambda: None
    m.get_current_tool_name = lambda: "Tool_weight"
    m.select_tool_profile = lambda name: log.append(("set_tool", name))
    m._record_grasp_end = lambda auto=False: None
    m.rg2 = FakeRG2([(0.7, 0)])  # 못 잡음 (원본 폭 = 오프셋 없는 폭 10.7mm, 13.5mm 이하)
    with pytest.raises(RuntimeError, match="Pump not gripped"):
        m.pump_pick()
    assert tcp["name"] == rm.GRIPPER_TCP and ("set_tool", rm.NOZZLE_TOOL_NAME) not in log
    m.rg2 = FakeRG2([(25.0, 2)])  # 잡음 (35mm)
    m.pump_pick()
    assert tcp["name"] == rm.PUMP_TCP and ("set_tool", rm.NOZZLE_TOOL_NAME) in log
    assert m.tool_before_pump == "Tool_weight"


def test_pump_fuel_requires_pump_tcp_and_does_not_switch():
    m, log, tcp = tcp_motion(rm.GRIPPER_TCP)
    with pytest.raises(RuntimeError, match="not 'Pump'"):
        m.pump_fuel()
    assert ("set_tcp", rm.PUMP_TCP) not in log
    m, log, tcp = tcp_motion(rm.PUMP_TCP)
    with pytest.raises(NotImplementedError):
        m.pump_fuel()
    assert moves_of(log, "movel") == []  # 그리퍼 기준 COVER_START 로 가지 않는다


def test_pump_store_switches_back_without_release_check():
    m, log, tcp = tcp_motion(rm.PUMP_TCP)
    m._pump_store_motion = lambda: None
    m.rg2 = FakeRG2([(0.3, 2)])  # 빈 채로 끝까지 닫아 grip detected 가 켜져 있어도
    m.pump_store()
    assert tcp["name"] == rm.GRIPPER_TCP


def test_pump_store_requires_pump_tcp():
    m, log, tcp = tcp_motion(rm.GRIPPER_TCP)
    m._pump_store_motion = lambda: pytest.fail("must not move")
    with pytest.raises(RuntimeError, match="not 'Pump'"):
        m.pump_store()


# --- cap_store ---

def test_matrix_to_zyz_pose_round_trip():
    for pose in ([561.68, 23.53, 118.35, 11.93, 125.77, 81.05], [624.63, 25.66, 144.81, 88.33, 99.42, 100.37],
                 [0, 0, 0, -120.0, 45.0, 170.0]):
        back = cv.matrix_to_zyz_pose(cv.zyz_pose_to_matrix(pose))
        assert cv.zyz_pose_to_matrix(back) == pytest.approx(cv.zyz_pose_to_matrix(pose), abs=1e-6)


def test_cap_store_view_pose_matches_saved_joints():
    from robo_shot_bridge import poses
    assert len(poses.CAP_STORE_VIEW_J) == 6 and len(poses.CAP_STORE_VIEW) == 6


def test_move_to_cap_store_view_lifts_turns_then_descends_by_joints():
    from robo_shot_bridge import poses
    robot = object.__new__(rm.DoosanMotion)
    start = list(poses.COVER_START)
    robot.get_current_cartesian_position = lambda: list(start)
    robot.get_current_joint_positions = lambda: list(poses.COVER_START_J)
    robot._wait = lambda t: None
    asked = []
    robot.nearest_joint_solution = lambda pose, ref: asked.append((list(pose), list(ref))) or [float(len(asked))] * 6
    moves = []
    robot.move_joints = lambda j, v, a: moves.append(("movej", list(j)))
    robot.move_task_position = lambda pose, v, a: moves.append(("movel", list(pose)))
    robot.move_to_cap_store_view()
    lifted = start[:2] + [start[2] + rm.CAP_STORE_LIFT_MM] + start[3:]
    assert asked[0] == (lifted, list(poses.COVER_START_J))  # 방향 그대로 위로, 지금 관절에 가까운 해
    assert asked[1] == (lifted[:3] + list(poses.CAP_STORE_VIEW[3:]), list(poses.CAP_STORE_VIEW_J))  # 위에서 회전
    assert moves == [("movej", [1.0] * 6), ("movej", [2.0] * 6), ("movej", list(poses.CAP_STORE_VIEW_J))]


def test_move_to_cap_store_view_falls_back_to_linear_without_ik():
    from robo_shot_bridge import poses
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_cartesian_position = lambda: list(poses.COVER_START)
    robot.get_current_joint_positions = lambda: list(poses.COVER_START_J)
    robot._wait = lambda t: None
    robot.nearest_joint_solution = lambda pose, ref: None
    moves = []
    robot.move_joints = lambda j, v, a: moves.append("movej")
    robot.move_task_position = lambda pose, v, a: moves.append("movel")
    robot.move_to_cap_store_view()
    assert moves == ["movel", "movel", "movej"]


def _ik_robot(solutions, current):
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_joint_positions = lambda: list(current)

    def ik(pose, space):
        value = solutions.get(space)
        if value is None:
            raise RuntimeError("no solution")
        return list(value)
    robot.inverse_kinematics = ik
    moves = []
    robot.move_joints = lambda j, v, a: moves.append(("movej", list(j)))
    robot.move_task_position = lambda p, v, a: moves.append(("movel", list(p)))
    robot.get_current_cartesian_position = lambda: [1.0, 2.0, 3.0, 40.0, 50.0, 60.0]
    return robot, moves


def test_return_to_cover_start_joint_moves_to_nearest_solution_with_j6_wrap():
    # 실물 ikin 값 (COVER_START, 해 2·3). 지금 J6 가 +270° 쯤 감겨 있으면 -72 대신 288 을 쓴다
    solutions = {2: [-0.5, 34.5, 106.1, 144.6, 17.2, -72.1], 3: [-0.5, 34.5, 106.0, -35.7, -17.2, 108.1],
                 0: [-0.3, 132.3, -106.1, 10.0, 100.1, 75.4], 5: [9000.0, 0, 0, 0, 0, 0]}
    robot, moves = _ik_robot(solutions, [-2.0, 30.0, 100.0, 150.0, 20.0, 280.0])
    robot.return_to_cover_start()
    assert moves == [("movej", [-0.5, 34.5, 106.1, 144.6, 17.2, -72.1 + 360.0])]


def test_return_to_cover_start_keeps_j6_inside_limit():
    solutions = {2: [-0.5, 34.5, 106.1, 144.6, 17.2, -72.1]}
    robot, moves = _ik_robot(solutions, [-0.5, 34.5, 106.1, 144.6, 17.2, -350.0])
    robot.return_to_cover_start()
    assert moves[0][1][5] == pytest.approx(-72.1)  # -432 는 한계 밖이라 쓰지 않는다
    assert all(abs(v) <= rm.CAP_JOINT6_LIMIT_DEG for v in moves[0][1])


def test_return_to_cover_start_falls_back_to_linear_move_without_ik():
    from robo_shot_bridge import poses
    robot, moves = _ik_robot({}, [0.0] * 6)
    robot.return_to_cover_start()
    assert moves == [("movel", list(poses.COVER_START[:3]) + [40.0, 50.0, 60.0])]


# --- 캡 TCP (쥔 캡 끝) ---

def test_cap_open_switches_to_cap_tcp_after_removal():
    m, log = make_motion()
    m.cap_vision = FakeVision([at(40)])
    m.cap_open_old()
    assert log[-1] == ("select_cap_tcp",)  # 빼고 물러난 뒤 마지막에 바꾼다


def test_select_cap_tcp_registers_when_missing(monkeypatch):
    robot = object.__new__(rm.DoosanMotion)
    tcp = {"name": rm.GRIPPER_TCP, "known": set()}
    robot.get_current_tcp_name = lambda: tcp["name"]

    def set_tcp(name):
        if name not in tcp["known"]:
            raise RuntimeError("Selecting TCP failed with result -1.")
        tcp["name"] = name
    robot.set_tcp = set_tcp
    mode = {"now": 1}
    robot._autonomous_mode, robot._manual_mode = 1, 0
    robot._get_robot_mode = lambda: mode["now"]
    robot.set_manual_mode = lambda: mode.update(now=0)
    robot.set_autonomous_mode = lambda: mode.update(now=1)

    def add_tcp(name, pos):
        if mode["now"] != 0:
            return -1  # 실물: 자동 모드에서는 등록 거절
        added.append((name, pos))
        tcp["known"].add(name)
        return 0
    added = []
    sys.modules["DSR_ROBOT2"].add_tcp = add_tcp
    robot.select_cap_tcp()
    assert mode["now"] == 1  # 자동 모드로 되돌림
    assert added == [(rm.CAP_TCP, [0.0, 0.0, 265.0, 0.0, 0.0, 0.0])]
    assert tcp["name"] == rm.CAP_TCP


def test_tcp_pose_moves_saved_pose_25mm_along_tool_z_for_cap_tcp():
    from robo_shot_bridge import poses
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_tcp_name = lambda: rm.GRIPPER_TCP
    assert robot.tcp_pose(poses.CAP_STORE_VIEW) == list(poses.CAP_STORE_VIEW)
    robot.get_current_tcp_name = lambda: rm.CAP_TCP
    moved = robot.tcp_pose(poses.CAP_STORE_VIEW)
    m = cv.zyz_pose_to_matrix(poses.CAP_STORE_VIEW)
    assert moved[:3] == pytest.approx(m[:3, 3] + m[:3, 2] * 25.0)
    assert moved[3:] == list(poses.CAP_STORE_VIEW[3:])  # 플랜지 자세는 같다


def test_gripper_step_leaves_cap_tcp():
    m, log, tcp = tcp_motion(rm.CAP_TCP)
    m.ensure_gripper_tcp()
    assert tcp["name"] == rm.GRIPPER_TCP


# --- cap_store: 카메라 뒤집고 거치대 보며 정렬 ---

class FakeHolderVision:
    def __init__(self, readings):
        self.readings = list(readings)

    def measure_box_3d(self, names, label):
        from robo_shot_bridge.cap_vision import CapVisionError
        assert tuple(names) == rm.CAP_STORE_HOLDER_CLASSES
        if not self.readings:
            raise CapVisionError("not found")
        return self.readings.pop(0)

    def intrinsics(self):
        return (600.0, 600.0, 320.0, 240.0)

    def flange_to_camera_pose(self):
        return np.eye(4)

    def set_status(self, text):
        pass


def holder_robot(readings):
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = FakeHolderVision(readings)
    robot.get_current_cartesian_position = lambda: [0, 0, 0, 0, 0, 0]
    robot.get_current_tool_flange_position = lambda: [0, 0, 0, 0, 0, 0]
    robot._wait = lambda t: None
    moves = []
    robot.move_tool_watching_force = lambda inc, v, a, f: moves.append(list(inc)) or False
    return robot, moves


def holder_at(x, y, z):
    """TCP = 카메라 = 플랜지인 가짜에서 TCP 좌표 (x, y, z) 의 거치대 → (px, py, 깊이)."""
    return (320.0 + x / z * 600.0, 240.0 + y / z * 600.0, z, None)


def test_holder_servo_aims_above_holder_and_lowers_while_approaching(monkeypatch):
    # 툴이 수평이라 베이스 +z(위) = 툴 -x 인 경우
    robot, moves = holder_robot([holder_at(10, -6, 120), holder_at(2, 1, 100), holder_at(0.5, 0.5, 80),
                                 holder_at(0.3, -0.2, 60)])
    # 베이스 +z(위) = 툴 -x, 베이스 +x = 툴 +y 인 수평 툴
    robot.base_vector_in_tool = lambda v: np.array([-v[2], v[0], v[1]])
    remaining, height = robot.approach_cap_holder_with_camera()
    # 60mm 까지 20mm 씩, 멈춤 거리에서는 옆(높이)만 보정 (가짜 측정은 올라간 것을 반영하지 않아 계속 보정)
    assert [mv[2] for mv in moves] == pytest.approx([20.0, 20.0, 20.0, 0.0])
    heights = [robot.cap_store_height(z, 120.0) for z in (100, 80, 60)]
    assert heights[0] < rm.CAP_STORE_START_RAISE_MM and heights == sorted(heights, reverse=True)  # 들어가며 낮춘다
    assert moves[0][:2] == pytest.approx([10.0 - heights[0] - rm.CAP_STORE_AIM_Z_TRIM_MM,
                                          -6.0 + rm.CAP_STORE_BASE_X_OFFSET_MM])  # 위(높이 + 보정) + 베이스 x
    assert all(mv[3:] == [0.0, 0.0, 0.0] for mv in moves)
    assert remaining == pytest.approx(60.0)
    robot.enter_cap_holder(remaining, height)
    last = moves[-1]
    assert last[2] == pytest.approx(60.0 - rm.CAP_STORE_FINAL_GAP_MM)
    assert last[0] == pytest.approx(height - rm.CAP_STORE_END_RAISE_MM)  # 남은 높이만큼 내려간다 (툴 +x = 베이스 -z)


def test_cap_store_height_goes_from_start_to_end_raise():
    assert rm.DoosanMotion.cap_store_height(150.0, 150.0) == rm.CAP_STORE_START_RAISE_MM
    assert rm.DoosanMotion.cap_store_height(rm.CAP_STORE_FINAL_GAP_MM, 150.0) == rm.CAP_STORE_END_RAISE_MM


def test_holder_servo_needs_the_holder_at_the_start():
    robot, moves = holder_robot([])
    with pytest.raises(RuntimeError, match="Cap holder not visible"):
        robot.approach_cap_holder_with_camera()
    assert moves == []


def test_holder_servo_continues_when_cap_hides_holder_up_close():
    robot, moves = holder_robot([holder_at(0, 0, 90)])
    assert robot.approach_cap_holder_with_camera()[0] == pytest.approx(70.0)


def test_cap_store_flips_camera_at_view_then_aligns():
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = object()
    calls = []
    robot.require_cap_gripped = lambda when: calls.append("grip")
    robot.ensure_cap_tcp = lambda: calls.append("cap_tcp")
    robot.return_to_cover_start = lambda: calls.append("cover_start")
    robot.move_to_cap_store_view = lambda: calls.append("view")
    robot.rotate_tool_z_with_joint6 = lambda deg: calls.append(("rz", deg))
    robot.raise_cap_in_base_z = lambda mm: calls.append(("up", mm))
    robot.approach_cap_holder_with_camera = lambda: calls.append("servo") or (70.0, 20.0)
    robot.enter_cap_holder = lambda remaining, height: calls.append(("enter", remaining, height))
    robot.move_cap_over_holder = lambda: calls.append("over")
    robot.push_cap_to_cover = lambda: calls.append("push")
    robot.release_cap_and_retreat = lambda: calls.append("release")
    robot.cap_store_align()
    robot.cap_store_push()
    robot.cap_store_release()
    assert calls == ["grip", "cap_tcp", "cover_start", "view", ("rz", -45.0), ("up", 25.0), "servo",
                     ("enter", 70.0, 20.0), "over", "grip", "push", "release"]


def push_robot(contact_on_push, pose=(0, 0, 0, 0, 0, 0)):
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_cartesian_position = lambda: list(pose)
    robot._wait = lambda t: None
    log = []
    robot.start_task_compliance = lambda stiffness: log.append("compliance_on")
    robot.release_compliance = lambda: log.append("compliance_off")
    robot.stop_motion = lambda: log.append("stop")

    def move(inc, v, a, f):
        log.append(("move", [round(x, 6) for x in inc], f))
        return False
    robot.move_tool_watching_force = move
    robot.push_until_opposing_force = lambda d, v, a, f: log.append(("push", d, f)) or contact_on_push
    return robot, log


def test_push_under_compliance_until_light_contact():
    robot, log = push_robot(True)
    robot.push_cap_to_cover()
    assert log == [
        "compliance_on",
        ("push", rm.CAP_STORE_PUSH_MAX_MM, rm.CAP_STORE_PUSH_FORCE_N),
        "compliance_off",
    ]


def test_raise_is_base_z_even_when_tool_is_horizontal():
    robot, log = push_robot(True, pose=(0, 0, 0, 0, 90, 0))  # 툴 z = 베이스 +x
    robot.raise_cap_in_base_z(25.0)
    up = cv.zyz_pose_to_matrix([0, 0, 0, 0, 90, 0])[:3, :3] @ np.array(log[0][1][:3])
    assert up == pytest.approx([0.0, 0.0, 25.0], abs=1e-6)


def test_push_without_contact_stops_with_error():
    robot, log = push_robot(False)
    with pytest.raises(RuntimeError, match="did not touch"):
        robot.push_cap_to_cover()
    assert log[-1] == "compliance_off"


def release_robot(rg2_states, reachable=True):
    robot = object.__new__(rm.DoosanMotion)
    robot.rg2 = FakeRG2(rg2_states)
    robot._wait = lambda t: None
    log = []
    robot.grip_open = lambda: log.append("open")
    robot.set_tcp = lambda name: log.append(("tcp", name))
    pose = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]

    def move(inc, v, a):
        log.append(("tool", list(inc)))
        if reachable:  # 컨트롤러가 거부하면 자세가 그대로다
            pose[2] += inc[2]
    robot.move_tool_relative_position = move
    robot.get_current_cartesian_position = lambda: list(pose)
    robot.return_to_cover_start = lambda: log.append("cover_start")
    return robot, log


def test_release_cap_opens_restores_tcp_backs_off_and_returns(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    robot, log = release_robot([(60.0, 0)])  # 놓음
    robot.release_cap_and_retreat()
    assert log == ["open", ("tcp", rm.GRIPPER_TCP), ("tool", [0.0, 0.0, -70.0, 0.0, 0.0, 0.0]), "cover_start"]


def test_release_cap_does_not_back_off_while_still_gripped(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    robot, log = release_robot([(10.9, 2)])  # 아직 쥠
    with pytest.raises(RuntimeError, match="release not confirmed"):
        robot.release_cap_and_retreat()
    assert log == ["open"]


def test_cap_store_push_limit_is_above_logged_noise():
    assert rm.CAP_STORE_PUSH_FORCE_N == 0.35  # 사용자 요청. 로그의 헛힘(최대 0.85N)보다 낮다


def test_cap_store_runs_approach_insert_leave_parts():
    robot = object.__new__(rm.DoosanMotion)
    calls = []
    robot.cap_store_approach = lambda: calls.append("approach")
    robot.cap_store_insert = lambda: calls.append("insert")
    robot.cap_store_leave = lambda: calls.append("leave")
    robot.cap_store()
    assert calls == ["approach", "insert", "leave"]


def test_pose_for_flange_puts_the_tcp_along_tool_z():
    flange = cv.zyz_pose_to_matrix([100.0, 200.0, 300.0, 0.0, 90.0, 0.0])  # 툴 z = 베이스 +x
    pose = rm.DoosanMotion.pose_for_flange(flange, 265.0)
    assert pose[:3] == pytest.approx([365.0, 200.0, 300.0])
    assert cv.zyz_pose_to_matrix(pose)[:3, :3] == pytest.approx(flange[:3, :3])


def test_cap_store_insert_needs_the_robot_at_pose_a():
    robot = object.__new__(rm.DoosanMotion)
    moves = []
    robot.move_flange_watching_force = lambda *args: moves.append(args)
    with pytest.raises(RuntimeError, match="cap_store_approach first"):
        robot.cap_store_insert()
    robot.dot_store_poses = {"above": np.eye(4), "a": np.eye(4), "b": np.eye(4)}
    robot.get_current_tool_flange_position = lambda: [50.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    with pytest.raises(RuntimeError, match="not at pose ABOVE"):
        robot.cap_store_insert()
    assert moves == []


def approach_robot(monkeypatch, tmp_path, middle):
    import json
    from robo_shot_bridge import dot_vision as dv
    record = {"holder": {"middle": [600.0, 240.0, 145.0], "angle_deg": -163.0}}
    record.update({key: np.eye(4).tolist() for key in ("view", "a", "b", "c")})
    teach = tmp_path / "teach.json"
    teach.write_text(json.dumps(record))
    monkeypatch.setattr(dv, "TEACH_FILE", teach)
    monkeypatch.setattr(dv, "measure_holder", lambda vision, count: (np.array(middle), -163.0))
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = object()
    for name in ("require_cap_gripped", "require_flange_at"):
        setattr(robot, name, lambda *args: None)
    for name in ("ensure_cap_tcp", "return_to_cover_start", "move_to_cap_store_view",
                 "require_tf_matches_controller"):
        setattr(robot, name, lambda: None)
    robot.move_to_pose_by_joints = lambda pose, joints: None
    robot._wait = lambda t: None
    robot.get_current_joint_positions = lambda: [0.0] * 6
    robot.nearest_joint_solution = lambda pose, joints: [0.0] * 6
    moves = []
    robot.move_flange_watching_force = lambda flange, z, v, name: moves.append((name, flange[:3, 3].copy()))
    return robot, moves


def test_cap_store_approach_shifts_pose_a_with_the_holder(monkeypatch, tmp_path):
    robot, moves = approach_robot(monkeypatch, tmp_path, [610.0, 220.0, 145.0])
    robot.cap_store_approach()
    assert [name for name, _ in moves] == ["above A"]
    assert moves[0][1] == pytest.approx([10.0, -20.0, rm.DOT_STORE_ABOVE_MM])
    assert robot.dot_store_poses["a"][:3, 3] == pytest.approx([10.0, -20.0, 0.0])


def test_cap_store_approach_refuses_a_far_holder(monkeypatch, tmp_path):
    robot, moves = approach_robot(monkeypatch, tmp_path, [600.0, 240.0, 175.0])  # 높이 30mm 차이
    with pytest.raises(RuntimeError, match="too far"):
        robot.cap_store_approach()
    assert moves == []


def test_cap_store_push_part_checks_grip_then_pushes_only():
    robot = object.__new__(rm.DoosanMotion)
    calls = []
    robot.require_cap_gripped = lambda when: calls.append("grip")
    robot.push_cap_to_cover = lambda: calls.append("push")
    robot.release_cap_and_retreat = lambda: calls.append("release")
    robot.cap_store_push()
    assert calls == ["grip", "push"]  # 그리퍼는 연 채로 두지 않는다 (놓기는 cap_store_release)


def test_robot_control_parts_are_motion_methods():
    from robo_shot_bridge import robot_control as rc
    for name in rc.SUB_STEPS:
        assert callable(getattr(rm.DoosanMotion, name))


def over_robot(current, tcp=rm.CAP_TCP):
    from robo_shot_bridge import poses
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_tcp_name = lambda: tcp
    pose = {"now": list(current)}
    robot.get_current_cartesian_position = lambda: list(pose["now"])
    robot.get_current_joint_positions = lambda: [0.0] * 6
    robot._wait = lambda t: None
    log = []

    def by_joints(p, ref):
        log.append(("tilt", list(p)))
        pose["now"] = list(p)  # 기울기를 맞춘 자세가 됨
    robot.move_to_pose_by_joints = by_joints
    robot.move_tool_watching_force = lambda inc, v, a, f: log.append(("tool", list(inc))) or False
    return robot, log


def test_move_cap_over_holder_tilts_in_place_then_goes_to_holder_pose():
    from robo_shot_bridge import poses
    target = poses.CAP_STORE_HOLDER
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_tcp_name = lambda: rm.GRIPPER_TCP
    goal = robot.tcp_pose(target)
    start = [goal[0] - 1.0, goal[1] - 72.0, goal[2] - 17.0, 11.0, 22.0, 33.0]  # 거치대 앞 (다른 기울기)
    robot, log = over_robot(start, tcp=rm.GRIPPER_TCP)
    robot.move_cap_over_holder()
    tilted = log[0][1]
    assert log[0][0] == "tilt" and tilted[:3] == start[:3]  # 캡 끝은 그대로, 방향만
    assert robot.tool_z_axis(tilted) == pytest.approx(robot.tool_z_axis(goal), abs=1e-6)  # 거치대 기울기
    step = np.array(log[1][1][:3])
    rotation = cv.zyz_pose_to_matrix(tilted)[:3, :3]
    assert start[:3] + rotation @ step == pytest.approx(goal[:3], abs=1e-6)  # 툴 증분으로 거치대 위 자세에 도착
    assert log[1][1][3:] == [0.0, 0.0, 0.0]


def test_move_cap_over_holder_uses_cap_tcp_pose():
    from robo_shot_bridge import poses
    robot, log = over_robot([0, 0, 0, 0, 0, 0])
    robot.get_current_cartesian_position = lambda: list(robot.tcp_pose(poses.CAP_STORE_HOLDER)[:3]) + [1.0, 2.0, 3.0]
    robot.move_cap_over_holder()
    goal = robot.tcp_pose(poses.CAP_STORE_HOLDER)
    assert goal[:3] != list(poses.CAP_STORE_HOLDER[:3])  # 캡 TCP 라 플랜지 같은 자리 = 25mm 앞 점
    assert robot.tool_z_axis(log[0][1]) == pytest.approx(robot.tool_z_axis(poses.CAP_STORE_HOLDER), abs=1e-6)


def test_move_cap_over_holder_refuses_when_far_off():
    from robo_shot_bridge import poses
    robot, log = over_robot([0, 0, 0, 0, 0, 0])
    with pytest.raises(RuntimeError, match="alignment looks wrong"):
        robot.move_cap_over_holder()
    assert log == []


# --- cover_open (wrist_cover_open.py 이식) ---

def test_fit_plane_normal_points_to_camera():
    rng = np.random.default_rng(0)
    uv = rng.uniform(-100, 100, (200, 2))
    points = np.c_[uv, 400 + 0.1 * uv[:, 0] + rng.normal(0, 0.5, 200)]
    _, normal, residual = cv.fit_plane(points)
    assert normal[2] < 0 and normal == pytest.approx([0.0995, 0.0, -0.995], abs=0.01)  # 카메라(원점) 쪽
    assert residual < 1.0


def test_cover_press_pose_puts_fingertip_in_front_of_push_point():
    point = np.array([700.0, 50.0, 200.0])
    down = np.array([0.0, 0.0, -1.0])
    approach = np.array([-1.0, 0.0, 0.0])
    tool_z = np.array([0.0, 1.0, 0.0])
    pose = rm.DoosanMotion.cover_press_pose(point, down, approach, tool_z, [1.0, 2.0, 3.0], 50.0)
    tip = np.array(pose[:3]) - tool_z * rm.COVER_TIP_SHORT_MM  # 실제 손끝
    assert tip == pytest.approx(point + down * rm.COVER_DOWN_MM + approach * 50.0)
    assert pose[3:] == [1.0, 2.0, 3.0]


class FakeCoverVision:
    def __init__(self, views):
        self.views = list(views)

    def measure_cover_3d(self, count=5):
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]

    def intrinsics(self):
        return (600.0, 600.0, 320.0, 240.0)

    def flange_to_camera_pose(self):
        return np.eye(4)

    def set_status(self, text):
        pass


def cover_view(closed=5, opened=0, push=(320.0, 240.0, 300.0), normal=(0.0, 0.0, -1.0), residual=1.0):
    return cv.CoverView(closed=closed, opened=opened, frames=5, push=push, push_frames=5 if push else 0,
                        normal=None if normal is None else np.array(normal), plane_residual_mm=residual,
                        plane_points=100)


def cover_robot(views, forces):
    """TCP 에서 카메라 광축(+z) 방향으로 보는 가짜 로봇. forces: 누르는 동안 읽히는 힘(z) 차례."""
    from robo_shot_bridge import poses
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = FakeCoverVision(views)
    pose = {"now": list(poses.COVER_START)}
    log = []
    robot.ensure_gripper_tcp = lambda: log.append("tcp")
    robot.force_grip_closed = lambda: log.append("close")
    robot._wait = lambda t: None
    robot.get_current_cartesian_position = lambda: list(pose["now"])
    robot.get_current_tool_flange_position = lambda: list(pose["now"])
    robot.get_current_joint_positions = lambda: [0.0, 0.0, 90.0, 0.0, 30.0, 0.0]
    robot.move_joints = lambda j, v, a: log.append(("movej", list(j)))

    def movel(p, v, a):
        log.append(("movel", [round(x, 1) for x in p], v))
        pose["now"] = list(p)
    robot.move_task_position = movel
    robot.move_to_pose_by_joints = lambda p, ref, speed_scale=1.0: movel(p, "j", None)
    robot.return_to_cover_start = lambda: log.append("cover_start")
    it = iter(forces)
    robot._base_reference = "base"
    robot.get_tool_force = lambda reference: log.append(("force", reference)) if reference != "base" else \
        [0.0, 0.0, next(it), 0, 0, 0]
    return robot, log


def test_cover_open_presses_until_target_force_then_retreats_and_checks_open():
    # 평면 법선(카메라 -z 반대)이 툴 z 와 가까워야 한다. 눌러서 4번째 전진에 10N
    robot, log = cover_robot([cover_view(), cover_view(), cover_view(closed=0, opened=5)],
                             [0.0, 0.0, 1.0, 5.0, 12.0])
    robot.cover_open()
    assert log[:3] == ["tcp", "close", ("movej", list(__import__("robo_shot_bridge.poses", fromlist=["x"]).HOME))]
    kinds = [e if isinstance(e, str) else e[0] for e in log]
    assert "cover_start" not in log and log[-1][0] == "movel"  # COVER_START 로 돌아가지 않는다
    pushes = [e for e in log if isinstance(e, tuple) and e[0] == "movel" and e[2] == rm.COVER_PUSH_VELOCITY * rm.COVER_OPEN_SPEED_SCALE]
    assert len(pushes) >= 4  # 6mm 앞 + 1mm 씩 전진 + 힘 빼기 + 후퇴


def test_cover_open_stops_when_cover_not_visible():
    robot, log = cover_robot([cover_view(closed=0, opened=0)], [0.0])
    with pytest.raises(RuntimeError, match="Closed cover not visible"):
        robot.cover_open()
    assert not any(e == "cover_start" for e in log)


def test_cover_open_backs_off_and_reports_overforce():
    robot, log = cover_robot([cover_view(), cover_view()], [0.0, 30.0])
    with pytest.raises(RuntimeError, match="force too high"):
        robot.cover_open()
    assert "cover_start" not in log and log[-1][0] == "movel"  # 힘 과다여도 뒤로 물러난다


def test_cover_open_reports_when_cover_still_closed():
    robot, log = cover_robot([cover_view(), cover_view(), cover_view(closed=5, opened=0)], [0.0, 12.0])
    with pytest.raises(RuntimeError, match="still looks closed"):
        robot.cover_open()


def test_cover_open_needs_vision():
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = None
    with pytest.raises(NotImplementedError):
        robot.cover_open()


# --- 미리보기 십자가 ---

def test_project_point_pinhole_and_behind_camera():
    cam = np.eye(4)
    assert cv.project_point([0.0, 0.0, 500.0], cam, (600.0, 600.0, 320.0, 240.0)) == pytest.approx((320.0, 240.0))
    u, v = cv.project_point([50.0, -25.0, 500.0], cam, (600.0, 600.0, 320.0, 240.0))
    assert (u, v) == pytest.approx((380.0, 210.0))
    assert cv.project_point([0.0, 0.0, -10.0], cam, (600.0, 600.0, 320.0, 240.0)) is None
    shifted = np.eye(4)
    shifted[:3, 3] = [100.0, 0.0, 0.0]  # 카메라가 베이스 +x 로 100mm → 같은 점이 왼쪽으로
    assert cv.project_point([100.0, 0.0, 500.0], shifted, (600.0, 600.0, 320.0, 240.0)) == pytest.approx((320.0, 240.0))


def test_draw_analysis_draws_marker_crosses_and_edge_label():
    frame = np.zeros((480, 640, 3), np.uint8)
    img = cv.draw_analysis(frame, cv.Analysis(), (), [(320.0, 240.0, "aim", (0, 0, 255)), (900.0, 240.0, "far", (255, 0, 0))])
    assert img[240, 320].tolist() == [0, 0, 255]  # 십자가 중심
    assert img[240, 628].any()  # 화면 밖은 가장자리에 그린다


def test_mark_target_sets_aim_and_axis_markers():
    robot = object.__new__(rm.DoosanMotion)
    seen = []
    robot.cap_vision = types.SimpleNamespace(set_markers=lambda m: seen.append(m), clear_markers=lambda: seen.append([]))
    robot.get_current_tool_flange_position = lambda: [0, 0, 0, 0, 0, 0]  # 플랜지 = 베이스 방향
    robot.mark_target([10.0, 20.0, 300.0], 'aim', holder_base=[1.0, 2.0, 3.0])
    (frame, point, name, _), (axis_frame, axis_point, axis_name, _), holder = seen[0]
    assert (frame, name) == ('base', 'aim') and list(point) == [10.0, 20.0, 300.0]
    assert (axis_frame, axis_name) == ('flange', 'axis') and list(axis_point) == [0.0, 0.0, 300.0]  # 목표 깊이의 툴 축 점
    assert holder[2] == 'holder'
    robot.clear_markers()
    assert seen[-1] == []


def test_mark_target_is_ignored_without_marker_support():
    robot = object.__new__(rm.DoosanMotion)
    robot.cap_vision = object()  # set_markers 가 없는 비전도 문제없이
    robot.mark_target([0.0, 0.0, 1.0])
    robot.clear_markers()


def test_holder_servo_marks_aim_each_measurement():
    robot, moves = holder_robot([holder_at(10, -6, 120), holder_at(0.3, -0.2, 60)])
    marks = []
    robot.cap_vision.set_markers = lambda m: marks.append(m)
    robot.approach_cap_holder_with_camera()
    assert len(marks) >= 2 and all(m[0][2] == 'aim' for m in marks)  # 측정마다 목표를 다시 그린다


def test_release_cap_stops_when_back_off_was_rejected(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    robot, log = release_robot([(60.0, 0)], reachable=False)
    with pytest.raises(RuntimeError, match="Backing off did not happen"):
        robot.release_cap_and_retreat()
    assert "cover_start" not in log


def test_tilt_only_orientation_keeps_rz():
    from robo_shot_bridge import poses
    start = list(poses.CAP_STORE_VIEW)
    goal_z = rm.DoosanMotion.tool_z_axis(poses.CAP_STORE_HOLDER)
    turned = rm.DoosanMotion.tilt_only_orientation(start, goal_z)
    a = cv.zyz_pose_to_matrix(start)[:3, :3]
    b = cv.zyz_pose_to_matrix(start[:3] + turned)[:3, :3]
    total = math.degrees(math.acos((np.trace(a.T @ b) - 1.0) / 2.0))
    tilt = math.degrees(math.acos(a[:, 2] @ goal_z))
    assert b[:, 2] == pytest.approx(goal_z, abs=1e-6)
    assert total == pytest.approx(tilt, abs=1e-6)  # 기울인 각도만큼만 돌고 축 회전은 없다
    assert rm.DoosanMotion.tilt_only_orientation(start, a[:, 2]) == pytest.approx(
        cv.matrix_to_zyz_pose(cv.zyz_pose_to_matrix(start))[3:], abs=1e-6)


def verify_robot(found):
    robot, log = release_robot([(60.0, 0)])
    robot.cap_vision = types.SimpleNamespace(
        count_class=lambda name, conf: log.append(("look", name)) or (found, 5, 0.9 if found else 0.0))
    robot.flip_wrist_180 = lambda: log.append("flip")
    return robot, log


def test_release_turns_camera_after_backing_off_and_checks_cap_on_holder(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    robot, log = verify_robot(5)
    robot.release_cap_and_retreat()
    assert log[2:] == [("tool", [0.0, 0.0, -rm.CAP_STORE_RETREAT_MM, 0.0, 0.0, 0.0]), "flip",
                       ("look", "fuel_cap_on_holder"), "cover_start"]


def test_release_reports_cap_not_on_holder_after_returning(monkeypatch):
    monkeypatch.setattr(rm, "CAP_GRIP_CHECK_ENABLED", True)
    robot, log = verify_robot(1)
    with pytest.raises(RuntimeError, match="not seen on the holder"):
        robot.release_cap_and_retreat()
    assert log[-1] == "cover_start"


def test_over_holder_goal_comes_from_measured_holder():
    from robo_shot_bridge import poses
    holder = np.array([626.0, 196.0, 112.0])
    hz = rm.DoosanMotion.tool_z_axis(poses.CAP_STORE_HOLDER)
    goal = rm.DoosanMotion.cap_over_goal(holder, hz)
    assert goal[2] == pytest.approx(112.0 + rm.CAP_STORE_END_RAISE_MM)  # 높이 = 거치대 중심 + 15mm
    step = goal - (holder + [rm.CAP_STORE_BASE_X_OFFSET_MM, 0.0, rm.CAP_STORE_END_RAISE_MM])  # 조준점에서 더 들어감
    assert np.linalg.norm(step) == pytest.approx(rm.CAP_STORE_OVER_DEPTH_MM)
    assert step[:2] / np.linalg.norm(step[:2]) == pytest.approx(hz[:2] / np.linalg.norm(hz[:2]))
    # 거치대가 옮겨지면 목표도 같이 옮겨진다
    assert rm.DoosanMotion.cap_over_goal(holder + [20.0, -30.0, 5.0], hz) - goal == pytest.approx([20.0, -30.0, 5.0])
    robot, log = over_robot([goal[0], goal[1] - 60.0, goal[2], 11.0, 22.0, 33.0])
    robot.cap_holder_base = holder
    robot.move_cap_over_holder()
    tilted, move = log[0][1], np.array(log[1][1][:3])
    assert np.array(tilted[:3]) + cv.zyz_pose_to_matrix(tilted)[:3, :3] @ move == pytest.approx(goal, abs=1e-6)



def test_watched_move_writes_every_force_sample_to_csv(monkeypatch, tmp_path):
    import csv
    monkeypatch.setattr(rm, "FORCE_LOG_DIR", tmp_path)
    robot = object.__new__(rm.DoosanMotion)
    robot.read_force_baseline = lambda: (1.0, 2.0, 3.0)
    robot.start_tool_relative_position = lambda *a: None
    robot.stop_motion = lambda: None
    robot.wait_for_motion = lambda: None
    robot._check_motion = lambda: 2  # 움직이는 중
    forces = iter([[1.0, 2.0, 3.1], [1.0, 2.0, 3.3], [1.0, 2.0, 3.7]])
    robot.get_tool_force = lambda: [*next(forces), 0, 0, 0]

    def push_cap_to_cover():
        return robot.move_tool_watching_force([0, 0, 30, 0, 0, 0], 5, 10, 0.5)
    assert push_cap_to_cover() is True
    rows = list(csv.DictReader(next(tmp_path.glob("*.csv")).open()))
    assert [row["step"] for row in rows] == ["push_cap_to_cover"] * 3  # 부른 동작 이름
    assert [float(row["change_n"]) for row in rows] == pytest.approx([0.1, 0.3, 0.7])
    assert rows[-1]["outcome"] == "contact" and rows[-1]["limit_n"] == "0.5"
    assert float(rows[0]["base_fz"]) == 3.0


def test_force_log_failure_does_not_stop_the_move(monkeypatch, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("x")
    monkeypatch.setattr(rm, "FORCE_LOG_DIR", blocked / "sub")  # 폴더를 만들 수 없음
    log = rm.ForceLog("s", [0, 0, 0], 1.0, [0, 0, 1])
    log.add([0, 0, 1], 1.0)
    log.close("contact")  # 예외 없이 끝난다


def opposing_robot(monkeypatch, fz_by_time, duration=3.0):
    """fz_by_time(경과 초) → Fz. 가짜 시계는 힘을 읽을 때마다 0.1초 간다."""
    clock = {"now": 0.0}
    monkeypatch.setattr(rm.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)
    robot = object.__new__(rm.DoosanMotion)
    robot.read_force_baseline = lambda: (0.0, 0.0, 0.0)
    robot.start_tool_relative_position = lambda *a: None
    stops = []
    robot.stop_motion = lambda: stops.append(clock["now"])
    robot.wait_for_motion = lambda: None
    robot._check_motion = lambda: 2 if clock["now"] < duration else IDLE

    def force():
        clock["now"] += 0.1
        return [0.0, 0.0, fz_by_time(clock["now"]), 0, 0, 0]
    robot.get_tool_force = force
    return robot, stops


def test_push_ignores_start_up_force_and_stops_on_opposing_force(monkeypatch):
    # 출발하면 -2.5N 이 되지만(닿지 않음) 기준이 되고, 2초부터 반력(음의 Fz)이 늘어난다
    robot, stops = opposing_robot(monkeypatch, lambda t: 0.0 if t < 0.35 else (-2.5 if t < 2.0 else -4.0))
    assert robot.push_until_opposing_force(30.0, 5.0, 10.0, 1.0) is True
    assert 2.0 <= stops[0] <= 2.2


def test_push_does_not_stop_on_force_along_the_push(monkeypatch):
    robot, stops = opposing_robot(monkeypatch, lambda t: 0.0 if t < 2.0 else 3.0)  # 미는 방향 쪽 변화
    assert robot.push_until_opposing_force(30.0, 5.0, 10.0, 1.0) is False
    assert stops == []


def test_push_stops_on_hard_collision_before_reference_is_ready(monkeypatch):
    robot, stops = opposing_robot(monkeypatch, lambda t: -9.0 if t > 0.3 else 0.0)
    with pytest.raises(RuntimeError, match="Unexpected contact"):
        robot.push_until_opposing_force(30.0, 5.0, 10.0, 1.0)
    assert stops


def test_move_flange_skips_a_zero_length_move():
    robot = object.__new__(rm.DoosanMotion)
    robot.get_current_tool_flange_position = lambda: [0.0] * 6
    robot.start_task_position = lambda *args: pytest.fail("should not move")
    robot.move_flange_watching_force(np.eye(4), 240.0, 8.0, "C")


@pytest.mark.parametrize("contacted", [True, False])
def test_seating_moves_b_and_c_by_the_extra_push(contacted):
    robot, log = push_robot(contacted)
    robot.get_current_tool_flange_position = lambda: [0.0, 7.0, 0.0, 0.0, 0.0, 0.0]
    c = np.eye(4)
    c[:3, 3] = [5.0, 0.0, 0.0]
    stored = {"b": np.eye(4), "c": c}
    if contacted:
        robot.seat_cap_against_cover(stored)
    else:
        with pytest.raises(RuntimeError, match="did not touch"):
            robot.seat_cap_against_cover(stored)
    assert stored["b"][:3, 3] == pytest.approx([0.0, 7.0, 0.0])
    assert stored["c"][:3, 3] == pytest.approx([5.0, 7.0, 0.0])
    assert log == ["compliance_on", ("push", rm.DOT_STORE_SEAT_MAX_MM, rm.CAP_STORE_PUSH_FORCE_N), "compliance_off"]


class MovableRG2:
    def __init__(self, width, obeys=True):
        self.width, self.obeys, self.commands = width, obeys, []

    def read(self):
        from robo_shot_bridge.rg2_feedback import RG2State
        return RG2State(self.width, self.width + 10.0, 0 if self.commands else 2)

    def move(self, width_mm, force_n):
        self.commands.append((width_mm, force_n))
        if self.obeys:
            self.width = width_mm


@pytest.mark.parametrize("obeys", [True, False])
def test_release_cap_partly_opens_to_the_release_width_and_verifies(obeys):
    robot = object.__new__(rm.DoosanMotion)
    robot.rg2 = MovableRG2(10.9, obeys)
    robot._wait = lambda t: None
    if obeys:
        robot.release_cap_partly()
    else:
        with pytest.raises(RuntimeError, match="release not confirmed"):
            robot.release_cap_partly()
    assert robot.rg2.commands == [(rm.DOT_STORE_RELEASE_WIDTH_MM, rm.DOT_STORE_RELEASE_FORCE_N)]


def test_rg2_move_writes_force_width_and_control():
    from robo_shot_bridge.rg2_feedback import RG2Feedback
    sent = []

    class Client:
        connected = True

        def write_registers(self, address, values, slave):
            sent.append((address, values, slave))
            return types.SimpleNamespace(isError=lambda: False)

    rg2 = RG2Feedback()
    rg2._client = Client()
    rg2.move(24.9, 20.0)
    assert sent == [(0, [200, 249, 16], 65)]
    with pytest.raises(ValueError):
        rg2.move(200.0, 20.0)


def test_release_cap_partly_accepts_the_width_measured_on_the_robot():
    robot = object.__new__(rm.DoosanMotion)
    robot.rg2 = MovableRG2(10.9)
    robot.rg2.move = lambda width, force: (robot.rg2.commands.append(width), setattr(robot.rg2, "width", 16.7))
    robot._wait = lambda t: None
    robot.release_cap_partly()


@pytest.mark.parametrize("flange_z,seated", [(4.0, True), (25.0, False)])
def test_lower_cap_stops_on_support_and_judges_the_height(flange_z, seated):
    robot = object.__new__(rm.DoosanMotion)
    legs = []
    robot.move_down_watching_support = lambda flange, name, ref: legs.append(name) or (True, 0.0)
    robot.get_current_tool_flange_position = lambda: [0.0, 0.0, flange_z, 0.0, 0.0, 0.0]
    stored = {"a": np.eye(4), "b": np.eye(4)}
    if seated:
        robot.lower_cap(stored)
    else:
        with pytest.raises(RuntimeError, match="above B"):
            robot.lower_cap(stored)
    assert legs == ["A"]


def test_support_force_is_the_base_up_component(monkeypatch):
    sys.modules.setdefault("DSR_ROBOT2", types.SimpleNamespace(DR_STATE_IDLE=0))
    monkeypatch.setitem(sys.modules, "DSR_ROBOT2", types.SimpleNamespace(DR_STATE_IDLE=0))
    monkeypatch.setattr(rm, "FORCE_LOG_DIR", None)
    clock = iter(i * 0.25 for i in range(100))
    monkeypatch.setattr(rm.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)
    robot = object.__new__(rm.DoosanMotion)
    # 툴 z = 베이스 +x (ZYZ 0, 90, 0) 이면 베이스 +z 는 툴 -x
    robot.get_current_tool_flange_position = lambda: [0.0, 0.0, 0.0, 0.0, 90.0, 0.0]
    robot.read_force_baseline = lambda: [0.0, 0.0, 0.0]
    forces = iter([[0.0, 0.0, 0.0]] * 8 + [[-1.5, 0.0, 0.0]] * 5)
    robot.get_tool_force = lambda: next(forces)
    stops = []
    robot.start_task_position = lambda *args: None
    robot.stop_motion = lambda: stops.append(1)
    robot.wait_for_motion = lambda: None
    robot._check_motion = lambda: 2
    contacted, reference = robot.move_down_watching_support(np.eye(4), "A", None)
    assert contacted and reference == pytest.approx(0.0) and stops == [1]


@pytest.mark.parametrize("obeys", [True, False])
def test_force_grip_closed_sends_zero_width_and_verifies(obeys):
    robot = object.__new__(rm.DoosanMotion)
    robot.rg2 = MovableRG2(16.7, obeys)
    robot._wait = lambda t: None
    log = []
    robot.grip_close = lambda: log.append("close")
    if obeys:
        robot.force_grip_closed()
    else:
        with pytest.raises(RuntimeError, match="did not close"):
            robot.force_grip_closed()
    assert log == ["close"]
    assert [width for width, _ in robot.rg2.commands] == [0.0]


def test_all_zero_tool_force_is_refused(monkeypatch):
    robot = object.__new__(rm.DoosanMotion)
    robot._tool_reference = 1
    reading = [[0.0] * 6]
    monkeypatch.setitem(sys.modules, "DSR_ROBOT2",
                        types.SimpleNamespace(get_tool_force=lambda ref: reading[0]))
    with pytest.raises(RuntimeError, match="exactly zero"):
        robot.get_tool_force()
    reading[0] = [0.0, -7.1, 5.4, 0.0, 0.0, 0.0]
    assert robot.get_tool_force()[1] == -7.1


def test_tool_force_reference_defaults_to_tool_and_can_be_base(monkeypatch):
    robot = object.__new__(rm.DoosanMotion)
    robot._tool_reference = "tool"
    refs = []
    monkeypatch.setitem(sys.modules, "DSR_ROBOT2",
                        types.SimpleNamespace(get_tool_force=lambda ref: refs.append(ref) or [1.0] * 6))
    robot.get_tool_force()
    robot.get_tool_force("base")
    assert refs == ["tool", "base"]


@pytest.mark.parametrize("answer,moved", [("y", True), ("", False)])
def test_manual_move_without_force_needs_an_explicit_yes(monkeypatch, answer, moved):
    from robo_shot_bridge import robot_control as rc
    robot = object.__new__(rm.DoosanMotion)

    def zero_force():
        raise rm.ZeroForceError("zero")
    robot.get_tool_force = zero_force
    robot.get_current_cartesian_position = lambda: [0.0] * 6
    robot.wait_for_motion = lambda: None
    monkeypatch.setattr("builtins.input", lambda prompt: answer)
    log = []
    result = rc.move_with_contact_stop(robot, lambda: log.append("move"))
    assert (result, log) == (("done", ["move"]) if moved else ("stopped", []))


def watching_robot(monkeypatch, forces, statuses):
    monkeypatch.setitem(sys.modules, "DSR_ROBOT2", types.SimpleNamespace(DR_STATE_IDLE=0))
    monkeypatch.setattr(rm, "FORCE_LOG_DIR", None)
    clock = iter(i * 0.2 for i in range(200))
    monkeypatch.setattr(rm.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(rm.time, "sleep", lambda s: None)
    robot = object.__new__(rm.DoosanMotion)
    robot.read_force_baseline = lambda: [-8.0, 1.5, 2.1]
    forces, statuses = iter(forces), iter(statuses)
    robot.get_tool_force = lambda: list(next(forces)) + [0.0] * 3
    robot._check_motion = lambda: next(statuses)
    robot.start_tool_relative_position = lambda *args: None
    stops = []
    robot.stop_motion = lambda: stops.append(1)
    robot.wait_for_motion = lambda: None
    return robot, stops




def test_a_real_force_change_is_still_contact(monkeypatch):
    robot, stops = watching_robot(monkeypatch, [[-8.0, 1.5, 9.0]] * 3, [2] * 3)
    assert robot.move_tool_watching_force([0, 0, 10, 0, 0, 0], 20, 20, 5.0) is True
    assert stops == [1]



def test_cap_store_moves_mark_their_target_on_the_preview():
    robot = object.__new__(rm.DoosanMotion)
    shown = []
    robot.cap_vision = types.SimpleNamespace(set_markers=shown.append, clear_markers=lambda: None)
    flange = cv.zyz_pose_to_matrix([100.0, 200.0, 300.0, 0.0, 0.0, 0.0])
    robot.get_current_tool_flange_position = lambda: [100.0, 200.0, 300.0, 0.0, 0.0, 0.0]
    robot.move_flange_watching_force(flange, 240.0, 8.0, "B")  # 이미 그 자리라 움직이지 않는다
    assert shown == []
    robot.read_force_baseline = lambda: (_ for _ in ()).throw(RuntimeError("stop here"))
    robot.get_current_tool_flange_position = lambda: [0.0] * 6
    with pytest.raises(RuntimeError, match="stop here"):
        robot.move_flange_watching_force(flange, 240.0, 8.0, "B")
    frame, point, label, _ = shown[-1][0]
    assert (frame, label) == ("base", "B")
    assert point == pytest.approx([100.0, 200.0, 540.0])


def tilted_start_robot(joints):
    m, log = make_motion()
    del m.move_to_tilted_cap_start  # 진짜 메서드를 쓴다
    m.get_current_joint_positions = lambda: [11.0, 0.7, 123.4, 22.6, 1.9, 58.0]
    asked = []

    def nearest(pose, current):
        asked.append(pose)
        return joints
    m.nearest_joint_solution = nearest
    return m, log, asked


def test_cap_open_starts_from_cover_start_tilted_about_the_tool_y():
    """J5 ≈ 0 이면 툴 힘이 0 (2026-12-03 실측) → COVER_START 를 툴 y 로 +15° 돌린 자세로 관절 이동해서 시작."""
    import numpy as np
    from robo_shot_bridge import cap_vision as cv
    m, log, asked = tilted_start_robot([-22.7, 4.8, 120.0, 71.4, 42.6, -11.9])
    m.move_to_tilted_cap_start()
    start = cv.zyz_pose_to_matrix(poses.COVER_START)
    tilted = cv.zyz_pose_to_matrix(asked[0])
    assert asked[0][:3] == pytest.approx(poses.COVER_START[:3])  # TCP 점은 그대로
    assert tilted[:3, 1] == pytest.approx(start[:3, 1], abs=1e-6)  # 툴 y 축으로 돌림
    turn = np.degrees(np.arctan2(tilted[:3, 2] @ start[:3, 0], tilted[:3, 2] @ start[:3, 2]))
    assert turn == pytest.approx(rm.CAP_OPEN_TILT_DEG)  # 툴 z 가 툴 +x 쪽으로 15°
    assert [e for e in log if e[0] == "movej"]


@pytest.mark.parametrize("joints", [[10.2, -2.8, 134.4, 64.8, -15.0, 15.8], [10.2, -2.8, 120.0, 64.8, 3.0, 15.8]])
def test_tilted_cap_start_refuses_j3_limit_or_singular_joints(joints):
    m, log, asked = tilted_start_robot(joints)
    with pytest.raises(RuntimeError, match="not moving"):
        m.move_to_tilted_cap_start()
    assert not [e for e in log if e[0] == "movej"]


def watch_robot(forces, travel_per_poll=1.0, polls_to_finish=40):
    """move_tool_watching_force 용 가짜: 폴마다 위치가 travel_per_poll mm 가고 forces[i] 를 읽는다."""
    m, log = make_motion()
    state = {"poll": 0, "x": 0.0, "moving": False}

    def start(inc, v, a):
        state["moving"] = True
    m.start_tool_relative_position = start
    m.read_force_baseline = lambda: [0.0, 0.0, 0.0]
    m.get_current_cartesian_position = lambda: [state["x"], 0.0, 0.0, 0.0, 0.0, 0.0]

    def force():
        i = min(state["poll"], len(forces) - 1)
        state["poll"] += 1
        state["x"] += travel_per_poll
        return forces[i] + [0.0, 0.0, 0.0]
    m.get_tool_force = force
    m._check_motion = lambda: (BUSY if state["poll"] < polls_to_finish and state["moving"] else IDLE)
    m.stop_motion = lambda: (log.append(("stop",)), state.update(moving=False))
    m.wait_for_motion = lambda: None
    return m, log


def test_watched_move_ignores_the_start_transient(monkeypatch):
    """2026-12-03: 허공에서 옆 이동 1.5mm 만에 이동 반대로 6.1N → 접촉으로 오판. 출발 구간은 판정하지 않는다."""
    monkeypatch.setattr(rm, "WATCH_SETTLE_MM", 8.0)
    monkeypatch.setattr(rm, "WATCH_TARE_S", 0.0)
    start_kick = [[0.0, 0.0, 0.0]] * 2 + [[-2.5, -5.5, 0.9]] * 4 + [[-0.5, -1.0, 0.0]] * 40
    m, log = watch_robot(start_kick)
    assert m.move_tool_watching_force([55.0, 118.0, 0.0, 0, 0, 0], 20.0, 20.0, 5.0) is False
    assert ("stop",) not in log


def test_watched_move_stops_on_contact_after_the_start(monkeypatch):
    monkeypatch.setattr(rm, "WATCH_SETTLE_MM", 8.0)
    monkeypatch.setattr(rm, "WATCH_TARE_S", 0.0)
    forces = [[0.0, 0.0, 0.0]] * 12 + [[0.0, 0.0, -6.0]] * 40
    m, log = watch_robot(forces)
    assert m.move_tool_watching_force([0.0, 0.0, 40.0, 0, 0, 0], 8.0, 10.0, 5.0) is True
    assert ("stop",) in log


def test_watched_move_stops_on_a_hard_hit_even_while_starting(monkeypatch):
    monkeypatch.setattr(rm, "WATCH_SETTLE_MM", 8.0)
    forces = [[0.0, 0.0, 0.0], [0.0, 0.0, -11.0]]
    m, log = watch_robot(forces)
    assert m.move_tool_watching_force([0.0, 0.0, 40.0, 0, 0, 0], 8.0, 10.0, 5.0) is True
    assert ("stop",) in log
