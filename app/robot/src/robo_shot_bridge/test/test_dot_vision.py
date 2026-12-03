"""dot_vision 의 순수 계산 확인 (카메라·ROS 없이 합성 영상)."""

import cv2
import numpy as np
import pytest

from robo_shot_bridge import dot_vision as dv
from robo_shot_bridge.cap_vision import CapVisionError

INTRINSICS = (600.0, 600.0, 320.0, 240.0)


def scene(distance_mm=40.0, depth_mm=200.0):
    frame = np.full((480, 640, 3), 220, np.uint8)
    half = distance_mm / 2.0 / depth_mm * INTRINSICS[0]
    cv2.circle(frame, (int(320 - half), 240), 20, (40, 40, 190), -1)  # 빨강
    cv2.circle(frame, (int(320 + half), 240), 20, (160, 60, 30), -1)  # 파랑
    return frame, np.full((480, 640), int(depth_mm), np.uint16)


def test_measures_the_two_dots():
    red, blue, _ = dv.measure_dots(*scene(), INTRINSICS)
    assert np.linalg.norm(red - blue) == pytest.approx(40.0, abs=1.0)
    assert red[2] == pytest.approx(200.0, abs=0.5)
    assert red[0] < blue[0]


def test_ignores_a_larger_red_object_elsewhere():
    frame, depth = scene()
    cv2.circle(frame, (80, 80), 30, (40, 40, 190), -1)
    red, _, _ = dv.measure_dots(frame, depth, INTRINSICS)
    assert red[0] == pytest.approx(-20.0, abs=1.0)


def test_rejects_a_pair_with_the_wrong_distance():
    with pytest.raises(CapVisionError):
        dv.measure_dots(*scene(distance_mm=70.0), INTRINSICS)


def test_holder_pose_returns_middle_and_horizontal_angle():
    middle, angle = dv.holder_pose([100.0, 0.0, 50.0], np.array([100.0, 40.0, 50.0]))
    assert middle == pytest.approx([100.0, 20.0, 50.0])
    assert angle == pytest.approx(90.0)


def test_shift_pose_follows_the_holder():
    flange = np.eye(4)
    flange[:3, 3] = [110.0, 0.0, 30.0]
    moved = dv.shift_pose(flange, ([100.0, 0.0, 0.0], 170.0), ([200.0, 50.0, 0.0], -100.0))  # +90도 (±180 경계)
    assert moved[:3, 3] == pytest.approx([200.0, 60.0, 30.0])
    assert moved[:3, 0] == pytest.approx([0.0, 1.0, 0.0])
