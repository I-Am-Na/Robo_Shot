"""주유건 잡기·넣기·꽂기 (pump_pick / pump_fuel / pump_store) 의 순수 계산과 안전 조건. 카메라·로봇 없이."""

import numpy as np
import pytest

from robo_shot_bridge import cap_vision as cv
from robo_shot_bridge import robot_motion as rm

INTRINSICS = (600.0, 600.0, 320.0, 240.0)


def box(x1, y1, x2, y2, name, conf=0.9):
    return (x1, y1, x2, y2, name, conf)


def test_spout_tip_is_the_end_away_from_the_grip():
    spout = box(100, 100, 200, 120, "nozzle_spout")
    assert cv.spout_tip([spout, box(220, 90, 260, 130, "nozzle_grip")]) == (100, 110)
    assert cv.spout_tip([spout]) == (150, 110)
    assert cv.spout_tip([box(100, 100, 200, 120, "nozzle_spout", 0.1)]) is None


def test_inlet_center_lies_on_the_surrounding_plane_not_in_the_hole():
    depth = np.full((480, 640), 300, np.uint16)
    depth[210:270, 290:350] = 360  # 구멍 안쪽
    view = cv.inlet_from_depth(depth, (290, 210, 350, 270), INTRINSICS)
    assert view.center == pytest.approx([0.0, 0.0, 300.0], abs=0.5)
    assert view.normal == pytest.approx([0.0, 0.0, -1.0], abs=1e-6)


def nozzle_robot(position):
    robot = object.__new__(rm.DoosanMotion)
    pose = list(position) + [0.0, 0.0, 0.0]
    robot.get_current_cartesian_position = lambda: list(pose)
    robot.moves = []

    def move(target, velocity, acceleration):
        robot.moves.append(target)
        pose[:] = target
    robot.move_task_position = move
    return robot


def test_nozzle_move_refuses_low_or_far_targets():
    robot = nozzle_robot([500.0, 0.0, 200.0])
    for target in ([500.0, 0.0, 60.0, 0, 0, 0], [900.0, 0.0, 200.0, 0, 0, 0]):
        with pytest.raises(RuntimeError, match="Safety check failed"):
            robot._nozzle_move(target, 8.0, 8.0)
    assert robot.moves == []
    robot._nozzle_move([520.0, 0.0, 200.0, 0, 0, 0], 8.0, 8.0)
    robot._nozzle_move([520.0, 0.0, 65.0, 0, 0, 0], 8.0, 8.0, rm.NOZZLE_PLACE_MIN_Z_MM)  # 꽂기는 바닥 60mm
    assert len(robot.moves) == 2


def test_insert_steps_need_the_inlet_first():
    robot = object.__new__(rm.DoosanMotion)
    robot.require_pump_tcp = lambda: None
    for step in (robot.pump_fuel_mid, robot.pump_fuel_approach, robot.pump_fuel_insert, robot.pump_withdraw):
        with pytest.raises(RuntimeError, match="pump_fuel_start first"):
            step()


def test_pick_steps_need_the_earlier_part():
    robot = object.__new__(rm.DoosanMotion)
    for step in (robot.pump_pick_refine, robot.pump_pick_grip, robot.pump_pick_lift):
        with pytest.raises(RuntimeError, match="pump_pick_ready"):
            step()


def test_nozzle_camera_is_the_original_calibration_for_both_tcps():
    """flange @ Tz(240) @ T_g2c == original: posx(GripperDA 240) @ T_g2c == posx(Pump 300) @ (T_g2c with z - 60)."""
    robot = object.__new__(rm.DoosanMotion)
    flange_pose = [400.0, 100.0, 500.0, 20.0, 150.0, 30.0]
    robot.get_current_tool_flange_position = lambda: list(flange_pose)
    t_g2c = rm.load_nozzle_camera()
    flange = cv.zyz_pose_to_matrix(flange_pose)
    gripper_tcp, pump_tcp = flange.copy(), flange.copy()
    gripper_tcp[:3, 3] += flange[:3, 2] * 240.0
    pump_tcp[:3, 3] += flange[:3, 2] * 300.0
    shifted = t_g2c.copy()
    shifted[2, 3] -= 60.0
    assert robot.nozzle_camera() == pytest.approx(gripper_tcp @ t_g2c)
    assert robot.nozzle_camera() == pytest.approx(pump_tcp @ shifted)


def test_handle_depth_is_the_nearest_15_percent_inside_the_box():
    depth = np.full((100, 100), 400, np.uint16)
    depth[40:60, 40:60] = np.arange(300, 700).reshape(20, 20)
    top = rm.DoosanMotion._box_top_depth(depth, (40, 40, 60, 60))
    inner = depth[44:57, 44:57].astype(float)
    assert top == pytest.approx(np.percentile(inner, 15))
    assert rm.DoosanMotion._box_top_depth(np.zeros((100, 100), np.uint16), (40, 40, 60, 60)) is None


def test_place_reads_the_lift_height_from_the_pick_record(tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "NOZZLE_GRASP_POSE_FILE", tmp_path / "grasp_pose.json")
    monkeypatch.setattr(rm, "NOZZLE_GRASP_END_FILE", tmp_path / "grasp_end_pose.json")
    robot = object.__new__(rm.DoosanMotion)
    robot.require_pump_tcp = lambda: None
    robot.nozzle_gripper_width = lambda: 35.0
    robot.pump_store_check()
    assert robot.nozzle_place["joints"] == rm.NOZZLE_GRASP_END_J
    assert robot.nozzle_place["descend"] == rm.NOZZLE_PLACE_DESCEND_MM
    (tmp_path / "grasp_pose.json").write_text(
        '{"grasp_j": [42.75, 2.58, 97.39, 0.01, 80.04, 42.76], "grasp_x": [274.3, 263.32, 120.21, 146.11, 179.97, 146.02],'
        ' "lift_j": [42.76, 2.05, 82.29, -0.0, 95.65, 42.77], "lift_x": [274.37, 263.38, 220.3, 125.68, 179.97, 125.59]}')
    robot.pump_store_check()
    assert robot.nozzle_place["joints"] == [42.76, 2.05, 82.29, -0.0, 95.65, 42.77]
    assert robot.nozzle_place["descend"] == pytest.approx(100.09)


def test_missing_model_file_is_reported_without_downloading(tmp_path):
    vision = object.__new__(cv.CapHandleVision)
    vision._models, vision._model_dir = None, tmp_path
    with pytest.raises(cv.CapVisionError, match=cv.DETECT_MODEL):
        vision._load_models()


def test_repository_has_the_models_the_code_loads():
    folder = cv.find_model_dir()
    assert (folder / cv.DETECT_MODEL).is_file() and (folder / cv.HANDLE_MODEL).is_file()
