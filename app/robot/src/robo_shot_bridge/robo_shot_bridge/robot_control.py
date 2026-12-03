#!/usr/bin/env python3
"""Control the Doosan M0609 robot or show its current position."""
# 두산 M0609의 현재 위치를 표시하거나 설정된 홈 자세로 이동합니다.
# 실행: ros2 run robo_shot_bridge robot_control [--action menu|status|ready]
# (주유 노드 fuel_motion_server backend:=doosan 과 동시에 쓰지 마세요. 같은 로봇에 명령이 섞입니다.)

import argparse
from contextlib import contextmanager
import math
import os
import select
import sys
import threading
import time
import traceback

from robo_shot_bridge import poses as pose_constants
from robo_shot_bridge.robot_motion import ZeroForceError, robot_session


ROBOT_ID = 'dsr01'
ROBOT_MODEL = 'm0609'
SLOW_VELOCITY = 10.0
SLOW_ACCELERATION = 10.0
FAST_VELOCITY = 80.0
FAST_ACCELERATION = 80.0
POSE_MOVE_VELOCITY = 70.0
POSE_MOVE_ACCELERATION = 70.0
# m: 자세 상수로 갈 때 관절 이동 (직선 이동은 손목 특이점·관절 한계 근처에서 안전 범위에 막힌다)
POSE_MOVE_JOINT_VELOCITY = 30.0  # 도/s
POSE_MOVE_JOINT_ACCELERATION = 30.0
POSE_MOVE_MAX_J3_DEG = 133.0  # J3 한계(±135°) 여유
HOME_POSITION_TOLERANCE = 0.5
# 접촉 후 물러날 때 쓰는 순응 제어 강성입니다 (X/Y/Z N/m, RX/RY/RZ Nm/rad).
POSE_MOVE_COMPLIANCE_STIFFNESS = (3000.0, 3000.0, 3000.0, 200.0, 200.0, 200.0)
# m·t 이동 중 시작 시점 대비 툴 힘 변화가 이보다 크면 외부 접촉으로 보고 멈춥니다(N).
POSE_MOVE_CONTACT_FORCE_LIMIT = 15.0
# 순응 제어를 켠 뒤 물러나는 명령을 보내기 전에 기다리는 시간(s). 바로 보내면 무시될 수 있습니다.
COMPLIANCE_SETTLE_TIME = 1.0
# 접촉으로 멈춘 뒤 뒤로 물러나는 거리(mm)와 속도·가속도입니다.
CONTACT_RETREAT_DISTANCE = 5.0
CONTACT_RETREAT_VELOCITY = 10.0
CONTACT_RETREAT_ACCELERATION = 20.0
# 멈출 때까지 이동한 거리가 이보다 작으면 이동 방향 대신 힘 방향으로 물러납니다(mm).
CONTACT_RETREAT_MIN_TRAVEL = 0.5
MAX_JOINT_INCREMENT = 50.0
MAX_TASK_TRANSLATION_INCREMENT = 200.0
MAX_TASK_ROTATION_INCREMENT = 90.0
TASK_AXES = ('x', 'y', 'z', 'rx', 'ry', 'rz')
JOINT_AXES = ('j1', 'j2', 'j3', 'j4', 'j5', 'j6')
AVAILABLE_TCP_NAMES = ('GripperDA_v1', 'Pump', 'GripperCap')  # GripperCap = 쥔 캡 끝 (cap_open 이 처음 쓸 때 등록)
# 순서대로 실행할 작업 동작입니다 (robot_motion.DoosanMotion 메서드 이름).
TASK_SEQUENCE = (
    'cover_open',
    'cap_open',
    'cap_store',
    'pump_pick',
    'pump_fuel',
    'pump_store',
    'cap_pick',
    'cap_close',
    'cover_close',
)
# 작업 동작의 일부만 따로 실행해 보는 부분 동작입니다 (r 메뉴에서 이름으로 실행, 순서 번호는 바뀌지 않음).
SUB_STEPS = {
    'cap_open_start': 'cap_open 0-1/9: gripper TCP, joint move to CAP_OPEN_START_J',
    'cap_open_align': 'cap_open 2/9: close, then +y 42 mm + camera J6 90 deg + ry -14 deg in one joint move',
    'cap_open_turn': 'cap_open 3/9: measure the handle (7 frames), turn the fingers to the bar angle',
    'cap_open_approach': 'cap_open 4/9: down 100 mm at a time with sideways correction, to 40 mm before the handle',
    'cap_open_near_fix': 'cap_open 5/9: open to 20 mm, measure close up, sideways correction (max 10 mm)',
    'cap_open_push': 'cap_open 6/9: push along tool z up to handle top + 50 mm, stop at 5 N',
    'cap_open_grip': 'cap_open 7/9: compliance on, close, check the width',
    'cap_open_unscrew': 'cap_open 8/9: turn tool z -90 deg, compliance off',
    'cap_open_retract': 'cap_open 9/9: back off 50 mm, check the grip, CAP_TCP',
    'cap_open_old': 'previous cap_open (cap box first, B-side turn, 15 mm servo steps)',
    'cap_store_approach': 'cap_store 1/3: go to the taught view, measure the colour dots, move to above pose A',
    'cap_store_insert': 'cap_store 2/3: down to A -> B -> push to the cover (gripper stays closed)',
    'cap_store_leave': 'cap_store 3/3: open partly at B, go to C, back off, open fully, COVER_START',
    'pump_pick_ready': 'pump_pick 1/6: open the gripper to 35 mm, ready joints',
    'pump_pick_look': 'pump_pick 2/6: look pose (example grasp + 100 mm), find the nozzle handle',
    'pump_pick_refine': 'pump_pick 3/6: open 35 mm, 30 mm above the grasp height, look again and correct',
    'pump_pick_grip': 'pump_pick 4/6: slowly down to the grasp height, close, check the width',
    'pump_pick_lift': 'pump_pick 5/6: lift 100 mm (stops unless the nozzle is held)',
    'pump_pick_tcp': 'pump_pick 6/6: width > 13.5 mm -> TCP Pump + tool Pump_weight',
    'pump_fuel_return': 'pump_fuel 1/5: back to the grasp-end pose (skipped when already there)',
    'pump_fuel_start': 'pump_fuel 2/5: start joints via the point behind/above, find the inlet',
    'pump_fuel_mid': 'pump_fuel 3/5: 70 mm in front, find the inlet again, align the nozzle tip',
    'pump_fuel_approach': 'pump_fuel 4/5: 40 mm in front, find the inlet again, align the nozzle tip',
    'pump_fuel_insert': 'pump_fuel 5/5: push toward the inlet center until 15 N (up to 150 mm)',
    'pump_withdraw': 'pump_store 1/8: back to where the push started, then the start pose (still gripped)',
    'pump_store_check': 'pump_store 2/8: Pump TCP check, load the grasp record',
    'pump_store_go': 'pump_store 3/8: back off and rise, joint move to the lifted grasp pose',
    'pump_store_down': 'pump_store 4/8: straight down as far as it was lifted (last 30 mm slowly)',
    'pump_store_release': 'pump_store 5/8: open the gripper to 35 mm (releases the nozzle)',
    'pump_store_up': 'pump_store 6/8: straight up 100 mm',
    'pump_store_home': 'pump_store 7/8: go home with the gripper open (8/8: gripper TCP, no release check)',
    'cap_pick_approach': 'cap_pick 1/3: taught view, measure the dots, open 20 mm, move before the cap',
    'cap_pick_grip': 'cap_pick 2/3: move to the grip pose, close, check the grip',
    'cap_pick_carry': 'cap_pick 3/3: lift off the holder, back to the view pose, then COVER_START (cap gripped)',
    'cap_close_approach': 'cap_close 1/3: find the open inlet, line the held cap up, stop 20 mm in front',
    'cap_close_push': 'cap_close 2/3 (from the current pose): push in under compliance until 4 N, then 4 mm more (no turn, keeps gripping)',
    'cap_close_turn': 'cap_close 3/3 (after cap_close_push): turn +90 deg under compliance, release, back off 50 mm',
    'cap_close_screw': '(old, not used by cap_close) push to contact, turn +90 deg under compliance, release, back off 50 mm',
    'cover_close_view': 'cover_close 1/3: tool -z 100 mm, then joint move to COVER_CLOSE_VIEW_J (sees the push point)',
    'cover_close_touch': 'cover_close 2/3: close the gripper, find the push point, touch it with the fingertips (stop on contact)',
    'cover_close_push': 'cover_close 3/3: tool z +40 (compliance), x -60, z +70, press in 1 mm steps until 5 N, back off -z 50 mm, HOME',
    'grip_partial_test': 'EMPTY gripper only: close, open to 15 mm, then fully (the arm does not move)',
}

def validate_position_values(values, label):
    """Validate six finite position values."""
    # 유한한 실수 형태의 위치 값 6개를 검증합니다.
    if not isinstance(values, list) or len(values) != 6:
        raise ValueError(f'{label} must contain exactly six values.')

    positions = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f'All {label} values must be finite numbers.')
        try:
            position = float(value)
        except OverflowError as error:
            raise ValueError(
                f'All {label} values must be finite numbers.'
            ) from error
        if not math.isfinite(position):
            raise ValueError(f'All {label} values must be finite numbers.')
        positions.append(position)
    return positions


def is_at_home_position(current_joints, home_joints):
    """Check whether every joint is within the configured home tolerance."""
    # 모든 관절이 설정된 홈 허용 오차 범위 안에 있는지 확인합니다.
    return all(
        abs(current - home) <= HOME_POSITION_TOLERANCE
        for current, home in zip(current_joints, home_joints)
    )


def format_position_values(values):
    """Format position values with two decimal places."""
    # 위치 값을 소수점 둘째 자리까지 표시 형식으로 변환합니다.
    return '[' + ', '.join(f'{value:.2f}' for value in values) + ']'


def get_cartesian_pose_constants():
    """Return valid six-value Cartesian pose constants from poses.py."""
    # poses.py에서 유효한 6개 값의 직교 좌표 포즈 상수를 반환합니다.
    pose_map = {}
    for name, values in vars(pose_constants).items():
        if (
            not name.isupper()
            or name == 'HOME'
            or name.endswith('_J')  # 관절 값 (예: COVER_START_J) 은 직교 자세가 아니다
            or not isinstance(values, list)
            or len(values) != 6
        ):
            continue
        try:
            pose_map[name] = validate_position_values(values, name)
        except ValueError as error:
            print(f'Ignoring invalid pose constant {name}: {error}')
    return dict(sorted(pose_map.items()))


def choose_pose_constant(pose_map):
    """Prompt for a named Cartesian pose constant or cancellation."""
    # 이름으로 직교 좌표 포즈 상수를 선택하거나 취소하도록 입력받습니다.
    print('Available Cartesian pose constants from poses.py:')
    for name, pose in pose_map.items():
        print(f'  {name}: {format_position_values(pose)}')
    while True:
        name = input('Pose constant name, or q to cancel: ').strip().upper()
        if name == 'Q':
            return None
        if name in pose_map:
            return name
        print(f"Enter one of {', '.join(pose_map)} or 'q'.")


def select_tcp(robot):
    """Select a registered controller TCP for all robot applications."""
    # 모든 로봇 프로그램에서 사용할 컨트롤러 TCP를 선택합니다.
    current_name = robot.get_current_tcp_name()
    print(f'Current TCP: {current_name or "(not selected)"}')
    for index, name in enumerate(AVAILABLE_TCP_NAMES, start=1):
        print(f'  {index} - {name}')
    print(
        'The active TCP is shared by robot_control.py and '
        'realsense_scan.py.'
    )
    print(
        'In autonomous mode, TCP selection temporarily switches to manual '
        'and then restores autonomous mode.'
    )
    choice = input(
        f'Select TCP [1-{len(AVAILABLE_TCP_NAMES)}; Enter cancels]: '
    ).strip()
    if not choice:
        print('TCP selection cancelled.')
        return
    try:
        index = int(choice)
    except ValueError:
        print('Invalid TCP selection; no change made.')
        return
    if not 1 <= index <= len(AVAILABLE_TCP_NAMES):
        print('Invalid TCP selection; no change made.')
        return
    name = AVAILABLE_TCP_NAMES[index - 1]

    if name == current_name:
        print(f'TCP {name!r} is already active.')
        return
    try:
        robot.set_tcp(name)
    except RuntimeError as error:
        print(f'Could not select TCP {name!r}: {error}')
        return
    print(f'Active TCP changed to: {name}')


def report_gripper_safety(robot):
    """Warn if the RG2 is in a safety error (it then ignores open/close commands)."""
    # 명령을 보낸 뒤 RG2 상태를 읽어, 안전 오류로 명령이 무시되고 있으면 알려 줍니다.
    try:
        state = robot.read_gripper_state()
    except RuntimeError as error:
        print(f'(Could not read RG2 feedback to confirm: {error})')
        return
    if state.safety_error:
        print(f'WARNING: RG2 {state.describe()}.')


def confirm_action(prompt):
    """Ask for an explicit yes/no confirmation."""
    # 사용자에게 명시적인 예 또는 아니오 확인을 요청합니다.
    while True:
        confirmation = input(prompt).strip().lower()
        if confirmation in ('y', 'n'):
            return confirmation == 'y'
        print("Please enter 'y' or 'n'.")


def parse_task_increments(raw_values):
    """Parse task-axis increments from text such as 'x 5, rz -2'."""
    # "x 5, rz -2"와 같은 텍스트에서 작업축별 증분을 해석합니다.
    increments = {axis: 0.0 for axis in TASK_AXES}
    supplied_axes = set()
    for item in raw_values.split(','):
        parts = item.replace('=', ' ').split()
        if len(parts) != 2:
            raise ValueError("Enter each task increment as 'axis value', e.g. x 5.")
        axis, raw_value = parts
        axis = axis.strip().lower()
        if axis not in increments:
            raise ValueError(
                f"Unknown task axis '{axis}'. Use x, y, z, rx, ry, or rz."
            )
        if axis in supplied_axes:
            raise ValueError(f"Task axis '{axis}' was entered more than once.")
        try:
            increments[axis] = float(raw_value.strip())
        except ValueError as error:
            raise ValueError(
                f"Value for task axis '{axis}' must be a number."
            ) from error
        supplied_axes.add(axis)

    increments = validate_position_values(
        [increments[axis] for axis in TASK_AXES], 'Task increments'
    )
    maximums = (
        [MAX_TASK_TRANSLATION_INCREMENT] * 3
        + [MAX_TASK_ROTATION_INCREMENT] * 3
    )
    if any(
        abs(value) > limit
        for value, limit in zip(increments, maximums)
    ):
        raise ValueError(f'Task increments exceed the per-axis limits: {maximums}.')
    return increments


def parse_joint_increments(raw_values):
    """Parse joint increments from text such as 'j1 20' or 'j1 5, j3 -2'."""
    # "j1 20" 또는 "j1 5, j3 -2"와 같은 텍스트에서 조인트별 증분을 해석합니다.
    increments = {axis: 0.0 for axis in JOINT_AXES}
    supplied_axes = set()
    for item in raw_values.split(','):
        parts = item.replace('=', ' ').split()
        if len(parts) != 2:
            raise ValueError(
                "Enter each joint increment as 'joint value', e.g. j1 5."
            )
        axis, raw_value = parts
        axis = axis.strip().lower()
        if axis not in increments:
            raise ValueError(
                f"Unknown joint '{axis}'. Use j1, j2, j3, j4, j5, or j6."
            )
        if axis in supplied_axes:
            raise ValueError(f"Joint '{axis}' was entered more than once.")
        try:
            increments[axis] = float(raw_value.strip())
        except ValueError as error:
            raise ValueError(
                f"Value for joint '{axis}' must be a number."
            ) from error
        supplied_axes.add(axis)

    increments = validate_position_values(
        [increments[axis] for axis in JOINT_AXES], 'Joint increments'
    )
    if any(abs(value) > MAX_JOINT_INCREMENT for value in increments):
        raise ValueError(
            f'Joint increments exceed the per-joint limit of '
            f'{MAX_JOINT_INCREMENT:g} degrees.'
        )
    return increments


def confirm_task_adjustment(prompt='Move to this base task position? [y/n/q]: '):
    """Ask whether to move, cancel, or return from task adjustment."""
    # 작업 이동을 수행할지, 취소할지, 조정 화면으로 돌아갈지 확인합니다.
    while True:
        confirmation = input(prompt).strip().lower()
        if confirmation in ('y', 'n', 'q'):
            return confirmation
        print("Please enter 'y', 'n', or 'q'.")


def adjust_joint_position(robot, velocity, acceleration):
    """Repeatedly apply joint increments until the user enters q."""
    # 조인트 증분(예: j1 5)을 q 입력까지 반복해서 입력받아 적용합니다.
    while True:
        raw_increments = input(
            'Enter joint and increment in degrees (e.g. j1 5, j3 -2; '
            f'max {MAX_JOINT_INCREMENT:g} each), or q to return: '
        ).strip()
        if raw_increments.lower() == 'q':
            print('Returning to the menu; no robot command sent.')
            return
        try:
            increments = parse_joint_increments(raw_increments)
        except ValueError as error:
            print(error)
            continue

        current = validate_position_values(
            robot.get_current_joint_positions(), 'Current joint position'
        )
        target = [
            position + delta for position, delta in zip(current, increments)
        ]
        print(f'Current joints (degrees): {format_position_values(current)}')
        print(
            f'Joint increments (degrees): {format_position_values(increments)}'
        )
        print(f'Target joints (degrees): {format_position_values(target)}')
        confirmation = confirm_task_adjustment(
            'Move to these joint positions? [y/n/q]: '
        )
        if confirmation == 'q':
            print('Returning to the menu; no robot command sent.')
            return
        if confirmation == 'n':
            print('Cancelled; enter another adjustment or q to return.')
            continue
        robot.move_joints(target, velocity, acceleration)
        print('Joint adjustment completed.')


class ContactDetected(Exception):
    """Raised when the tool force shows an external contact."""
    # 툴 힘 변화로 외부 접촉이 감지되었음을 알립니다.

    def __init__(self, force, change):
        super().__init__('External contact detected.')
        self.force = force
        self.change = change


def zyz_rotation(pose):
    """Return the 3x3 rotation (rows) of a Doosan ZYZ pose in degrees."""
    # 두산 ZYZ 오일러 각(도) 자세의 3x3 회전 행렬을 계산합니다.
    a, b, c = (math.radians(value) for value in pose[3:6])
    ca, sa, cb, sb, cc, sc = (
        math.cos(a), math.sin(a), math.cos(b), math.sin(b),
        math.cos(c), math.sin(c),
    )
    return [
        [ca * cb * cc - sa * sc, -ca * cb * sc - sa * cc, ca * sb],
        [sa * cb * cc + ca * sc, -sa * cb * sc + ca * cc, sa * sb],
        [-sb * cc, sb * sc, cb],
    ]


def retreat_after_contact(robot, start_pose, force_change_tool):
    """Back off CONTACT_RETREAT_DISTANCE mm away from the contact."""
    # 접촉으로 멈춘 뒤, 왔던 방향의 반대로 CONTACT_RETREAT_DISTANCE mm 물러납니다.
    try:
        current = robot.get_current_cartesian_position()
        travel = [now - start for now, start in zip(current[:3], start_pose[:3])]
        travel_length = math.hypot(*travel)
        if travel_length >= CONTACT_RETREAT_MIN_TRAVEL:
            direction = [-value / travel_length for value in travel]
            reason = 'opposite to the motion direction'
        else:
            # 거의 움직이지 않았으면(회전 등) 접촉 힘이 미는 방향(툴→베이스 변환)으로 물러납니다.
            rotation = zyz_rotation(current)
            force_base = [
                sum(rotation[row][col] * force_change_tool[col] for col in range(3))
                for row in range(3)
            ]
            force_length = math.hypot(*force_base)
            if force_length == 0.0:
                print('Cannot tell which way to retreat; staying in place.')
                return
            direction = [value / force_length for value in force_base]
            reason = 'along the contact force'
        target = list(current)
        for axis in range(3):
            target[axis] += direction[axis] * CONTACT_RETREAT_DISTANCE
    except RuntimeError as error:
        print(f'Retreat failed: {error}; the robot stays where it stopped.')
        return

    print(
        f'Turning on compliance control and retreating '
        f'{CONTACT_RETREAT_DISTANCE:g} mm {reason} '
        f'at {CONTACT_RETREAT_VELOCITY:g} mm/s.'
    )
    started = False
    try:
        robot.start_task_compliance(POSE_MOVE_COMPLIANCE_STIFFNESS)
        try:
            time.sleep(COMPLIANCE_SETTLE_TIME)
            robot.start_task_position(
                target, CONTACT_RETREAT_VELOCITY, CONTACT_RETREAT_ACCELERATION
            )
            started = robot.wait_for_motion()
        except BaseException:
            robot.stop_motion()
            raise
        finally:
            robot.release_compliance()
    except RuntimeError as error:
        print(f'Compliant retreat failed: {error}')
    except KeyboardInterrupt:
        print('Retreat stopped by Ctrl+C; robot stopped.')
        return
    if started:
        print('Retreat completed (compliance control released).')
        return

    # 순응 제어 상태에서 물러나는 명령이 실행되지 않으면 일반 위치 제어로 물러납니다.
    print(
        'The compliant retreat did not move; retreating with normal '
        'position control instead.'
    )
    try:
        robot.move_task_position(
            target, CONTACT_RETREAT_VELOCITY, CONTACT_RETREAT_ACCELERATION
        )
        print('Retreat completed.')
    except RuntimeError as error:
        print(f'Retreat failed: {error}; the robot stays where it stopped.')


def move_without_contact_stop(robot, start_motion, reason):
    """Manual move while there is no force signal: only after an explicit yes; Ctrl+C stops."""
    # 힘 값이 안 올 때도 사람이 팔을 빼낼 수 있게 합니다. 접촉 감지·자동 후퇴는 없습니다.
    print(f'WARNING: {reason}')
    answer = input('Move WITHOUT contact detection? Watch the robot and keep the E-stop ready [y/N]: ')
    if answer.strip().lower() != 'y':
        print('No robot command sent.')
        return 'stopped'
    try:
        start_motion()
        robot.wait_for_motion()
    except KeyboardInterrupt:
        robot.stop_motion()
        print('Soft stop requested; robot stopped.')
        return 'stopped'
    except Exception:
        robot.stop_motion()
        print('Error during the move; robot stopped.')
        raise
    return 'done'


def move_ignoring_contact(robot, start_motion):
    """Manual move (m, t) that does not watch the tool force: only Ctrl+C or the E-stop stop it.

    Returns 'done' or 'stopped'.
    """
    # 사용자 요청(2026-12-03): m·t 는 접촉을 감지해도 멈추지 않는다. 부딪혀도 계속 가므로 지켜보며 쓴다.
    try:
        start_motion()
        started = robot.wait_for_motion()
    except KeyboardInterrupt:
        robot.stop_motion()
        print('Soft stop requested; robot stopped.')
        return 'stopped'
    except Exception:
        robot.stop_motion()
        print('Error during the move; robot stopped.')
        raise
    if started is False:  # 2초 안에 움직이지 않았다: 제어기가 거부했을 수 있다
        print('The robot did not start moving; check the teach pendant for an alarm.')
        return 'stopped'
    return 'done'


def move_with_contact_stop(robot, start_motion):
    """Run a normal motion; on an external contact stop and back off compliantly.

    start_motion starts an asynchronous robot motion.
    Returns 'done', 'contact', or 'stopped'.
    """
    # 일반 위치 제어로 이동하다가 외부 접촉이 감지되면 멈추고, 순응 제어를 켜서 물러납니다.
    try:
        start_force = robot.get_tool_force()
        start_pose = robot.get_current_cartesian_position()
    except ZeroForceError as error:
        return move_without_contact_stop(robot, start_motion, error)
    except RuntimeError as error:
        print(f'Cannot read the robot state: {error}; no robot command sent.')
        return 'stopped'

    def check_contact():
        force = robot.get_tool_force()
        change = math.dist(force[:3], start_force[:3])
        if change > POSE_MOVE_CONTACT_FORCE_LIMIT:
            raise ContactDetected(force, change)

    try:
        start_motion()
        robot.wait_for_motion(check_contact)
    except ContactDetected as contact:
        robot.stop_motion()
        force = contact.force
        print(
            f'CONTACT DETECTED: tool force changed by {contact.change:.1f} N '
            f'(limit {POSE_MOVE_CONTACT_FORCE_LIMIT:g} N); robot stopped.'
        )
        print(
            '  Tool force X/Y/Z (N): '
            f'{force[0]:.2f}, {force[1]:.2f}, {force[2]:.2f}'
        )
        force_change = [
            now - start for now, start in zip(force[:3], start_force[:3])
        ]
        retreat_after_contact(robot, start_pose, force_change)
        return 'contact'
    except KeyboardInterrupt:
        robot.stop_motion()
        print('Soft stop requested; robot stopped.')
        return 'stopped'
    except Exception:
        robot.stop_motion()
        print('Error during the move; robot stopped.')
        raise
    return 'done'


def move_to_pose_constant(robot):
    """Move to a selected pose constant from poses.py by a joint move (IK solution nearest the current joints)."""
    # poses.py 에서 고른 자세로 '관절 이동'합니다. 저장된 자세는 GripperDA_v1 TCP 기준입니다.
    from robo_shot_bridge.robot_motion import CAP_TCP, GRIPPER_TCP

    pose_map = get_cartesian_pose_constants()
    if not pose_map:
        print('No valid Cartesian pose constants are available in poses.py.')
        return
    name = choose_pose_constant(pose_map)
    if name is None:
        print('Cancelled; no robot command sent.')
        return
    try:
        robot.require_autonomous_mode()
        tcp = robot.get_current_tcp_name()
        if tcp == GRIPPER_TCP:
            target = pose_map[name]
        elif tcp == CAP_TCP:
            target = robot.tcp_pose(pose_map[name])  # 같은 플랜지 자세가 되도록
        else:
            print(f'Active TCP is {tcp!r}; the pose constants are for {GRIPPER_TCP!r}. '
                  'Select it with tcp first. No robot command sent.')
            return
        current = robot.get_current_joint_positions()
        joints = robot.nearest_joint_solution(target, current)
    except RuntimeError as error:
        print(f'Cannot move to {name}: {error}')
        return
    if joints is None:
        print(f'Cannot move to {name}: no inverse-kinematics solution. No robot command sent.')
        return
    if abs(joints[2]) > POSE_MOVE_MAX_J3_DEG:
        print(f'Cannot move to {name}: J3 would be {joints[2]:.1f} deg (limit {POSE_MOVE_MAX_J3_DEG:g}).')
        return

    print(f'Target pose constant {name} (base-frame TCP, mm/degrees):')
    print(f'  {format_position_values(target)}')
    print(f'Joint move: {format_position_values(current)}')
    print(f'         -> {format_position_values(joints)}')
    print('  change:   ' + format_position_values([j - c for j, c in zip(joints, current)]))
    print(f'Joint velocity/acceleration: {POSE_MOVE_JOINT_VELOCITY}/{POSE_MOVE_JOINT_ACCELERATION} deg/s')
    print(
        'Contact is NOT detected (it keeps moving if it hits something). '
        'Only Ctrl+C or the E-stop stops it.'
    )
    print('A joint move does not follow a straight line: check the whole arm path is clear.')
    if not confirm_action(f'Move to {name}? [y/n]: '):
        print('Cancelled; no robot command sent.')
        return
    try:
        result = move_ignoring_contact(
            robot,
            lambda: robot.start_joint_position(
                joints, POSE_MOVE_JOINT_VELOCITY, POSE_MOVE_JOINT_ACCELERATION
            ),
        )
    except RuntimeError as error:
        print(f'Move to {name} failed: {error}')
        return
    if result == 'done':
        print(f'Moved to pose constant {name}.')
    elif result == 'contact':
        print(f'Move to {name} stopped by external contact.')


def report_compliant_adjustment(robot, start_motion, label):
    """Run one t adjustment (contact is not detected; Ctrl+C stops)."""
    # t 조정 한 번을 실행하고 결과를 출력합니다. 접촉 감지는 하지 않습니다.
    try:
        result = move_ignoring_contact(robot, start_motion)
    except RuntimeError as error:
        print(f'{label} failed: {error}')
        return
    if result == 'done':
        print(f'{label} completed.')
    elif result == 'contact':
        print(f'{label} stopped by external contact.')


def adjust_task_position(robot, velocity, acceleration):
    """Repeatedly apply base or active tool-frame task increments."""
    # 베이스 또는 활성 툴 좌표계 증분을 q 입력까지 반복 적용합니다.
    print(
        'Contact is NOT detected (it keeps moving if it hits something). '
        'Only Ctrl+C or the E-stop stops it.'
    )
    coordinate_frame = 'base'
    while True:
        frame_label = (
            'BASE' if coordinate_frame == 'base' else 'TOOL (active TCP)'
        )
        raw_increments = input(
            f'Current coordinate frame: {frame_label}. '
            'Enter axes and increments (e.g. x 5, rz -2), '
            'b=BASE, t=TOOL, or q to return: '
        ).strip()
        if raw_increments.lower() == 'q':
            print('Returning to the menu; no robot command sent.')
            return
        if raw_increments.lower() in ('b', 't'):
            coordinate_frame = (
                'base' if raw_increments.lower() == 'b' else 'tool'
            )
            frame_label = (
                'BASE' if coordinate_frame == 'base' else 'TOOL (active TCP)'
            )
            print(f'Coordinate frame changed to {frame_label}.')
            continue
        try:
            increments = parse_task_increments(raw_increments)
        except ValueError as error:
            print(error)
            continue

        if coordinate_frame == 'base':
            current = validate_position_values(
                robot.get_current_cartesian_position(),
                'Current base task position',
            )
            target = [
                position + delta
                for position, delta in zip(current, increments)
            ]
            print(
                'Current base task position: '
                f'{format_position_values(current)}'
            )
            print(
                'Base-frame increments: '
                f'{format_position_values(increments)}'
            )
            print(
                'Target base task position: '
                f'{format_position_values(target)}'
            )
            confirmation = confirm_task_adjustment()
            if confirmation == 'q':
                print('Returning to the menu; no robot command sent.')
                return
            if confirmation == 'n':
                print('Cancelled; enter another adjustment or q to return.')
                continue
            report_compliant_adjustment(
                robot,
                lambda: robot.start_task_position(
                    target, velocity, acceleration
                ),
                'Base-frame adjustment',
            )
            continue

        print(
            'Active TCP/tool-frame increments (XYZ mm, RXYZ degrees): '
            f'{format_position_values(increments)}'
        )
        confirmation = confirm_task_adjustment(
            'Move by these increments in the active TCP/tool frame? [y/n/q]: '
        )
        if confirmation == 'q':
            print('Returning to the menu; no robot command sent.')
            return
        if confirmation == 'n':
            print('Cancelled; enter another adjustment or q to return.')
            continue
        report_compliant_adjustment(
            robot,
            lambda: robot.start_tool_relative_position(
                increments, velocity, acceleration
            ),
            'Tool-relative adjustment',
        )


def parse_args():
    """Parse command-line options."""
    # 명령줄 옵션을 해석합니다.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--action',
        choices=('menu', 'status', 'ready'),
        default='menu',
        help='show the action menu (default), print current position, or go home',
    )
    parser.add_argument(
        '--no-preview',
        action='store_true',
        help='do not show the camera window with YOLO detections',
    )
    parser.add_argument(
        '--record',
        action='store_true',
        help='record the wrist camera (raw + preview video, poses, depth) to ~/.ros/robo_shot_video',
    )
    return parser.parse_args()


def run_sequence_step(robot, index):
    """Run one TASK_SEQUENCE step and report the result; return True if it completed."""
    # TASK_SEQUENCE의 한 동작을 실행하고 결과를 출력합니다. 끝까지 했으면 True.
    return run_named_step(robot, TASK_SEQUENCE[index], f'step {index + 1}/{len(TASK_SEQUENCE)}')


def run_named_step(robot, name, label):
    """Run one robot_motion method by name (a task step or a SUB_STEPS part) and report the result."""
    print(f'Running {label}: {name}')
    mark_event = getattr(getattr(robot, 'cap_vision', None), 'mark_event', None)
    if mark_event is not None:
        mark_event(f'start {name}')
    try:
        return _run_named_step(robot, name)
    finally:
        if mark_event is not None:
            mark_event(f'end {name}')


def _run_named_step(robot, name):
    # 어떤 오류가 나도(Ctrl+C 포함) 로봇을 멈추고 메뉴로 돌아갑니다. 메뉴에서 q 나 Ctrl+C 로 끝냅니다.
    # 끝까지 했으면 True, 멈췄거나 실패했으면 False 를 돌려준다 (a: 연속 실행이 다음 동작으로 갈지 정한다).
    try:
        getattr(robot, name)()
    except (NotImplementedError, RuntimeError) as error:
        print(f'{name} stopped: {error}')
        return False
    except StopRequested:
        print(f'\n{name} stopped by the stop key; stopping the robot.')
        stop_robot_after_error(robot)
        return False
    except KeyboardInterrupt:
        print(f'\n{name} interrupted (Ctrl+C); stopping the robot.')
        stop_robot_after_error(robot)
        return False
    except Exception as error:  # noqa: BLE001 - 예상 못한 오류로 프로그램이 끝나지 않게
        print(f'{name} failed with an unexpected error: {type(error).__name__}: {error}')
        traceback.print_exc()
        stop_robot_after_error(robot)
        return False
    print(f'{name} completed.')
    return True


def stop_robot_after_error(robot):
    """Best-effort motion stop after a task step failed unexpectedly."""
    # 단계가 예상 못한 오류로 끝났을 때 혹시 움직이고 있을 로봇을 멈춥니다 (실패해도 메뉴로 돌아감).
    try:
        robot.stop_motion()
    except BaseException as error:  # noqa: BLE001
        print(f'Could not confirm the robot stopped ({type(error).__name__}: {error}). '
              'Use the emergency stop if it is still moving.')


# --- a: 1~9 연속 실행, x/ESC/스페이스: 중단하고 r 메뉴로 ---
RUN_ALL_STOP_KEYS = ('x', ' ', '\x1b')  # 연속 실행 중 누르면 로봇을 세우고 r 메뉴로 돌아간다


class StopRequested(KeyboardInterrupt):
    """The run-all stop key was pressed (raised before the next robot command)."""


class RunAllStopper:
    """While running all steps, read the stop key and stop the robot.

    두산 API 는 메인 스레드에서만 부른다. 키를 읽는 스레드는 두 가지만 한다:
    1) 정지 전용 노드(자기 executor)로 move_stop 을 보내 지금 움직임을 바로 세운다 (두산 노드와 섞이지 않는다)
    2) requested 를 켠다 → 메인 스레드가 다음 로봇 명령(movel·movej·mwait·check_motion·wait)을 부르기 전후에
       StopRequested 를 내서 그 동작을 빠져나온다 (동작 코드의 finally 에서 순응 제어 해제 등은 그대로 한다).
    Ctrl+C 를 쓰지 않는 까닭: rclpy 가 SIGINT 를 잡아 로봇 통신까지 끊을 수 있다.
    """

    GUARDED = ('_movej', '_movel', '_movec', '_amovel', '_amovec', '_mwait', '_check_motion', '_wait')

    def __init__(self, robot):
        self.robot = robot
        self.requested = threading.Event()
        self._closing = threading.Event()
        self._originals = {}
        self._thread = None
        self._terminal = None
        self._node = self._executor = self._client = None

    def __enter__(self):
        for name in self.GUARDED:
            original = getattr(self.robot, name)
            self._originals[name] = original
            setattr(self.robot, name, self._guard(original))
        try:
            import rclpy
            from rclpy.executors import SingleThreadedExecutor
            from dsr_msgs2.srv import MoveStop

            self._node = rclpy.create_node('robo_shot_run_all_stop', namespace=ROBOT_ID)
            self._executor = SingleThreadedExecutor()
            self._executor.add_node(self._node)
            self._client = self._node.create_client(MoveStop, 'dsr_controller2/motion/move_stop')
        except Exception as error:  # noqa: BLE001 - 정지 노드가 없어도 다음 명령 전에는 멈춘다
            print(f'Warning: stop service client unavailable ({error}); '
                  'the stop key will stop before the next robot command only.')
        if sys.stdin.isatty():
            import termios
            import tty

            fd = sys.stdin.fileno()
            self._terminal = termios.tcgetattr(fd)
            tty.setcbreak(fd)  # Enter 없이 키 하나로
            self._thread = threading.Thread(target=self._listen, daemon=True)
            self._thread.start()
        else:
            print('Warning: stdin is not a terminal; the stop key is not available (use the emergency stop).')
        return self

    def __exit__(self, *exc):
        self._closing.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        if self._terminal is not None:
            import termios

            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._terminal)
        for name, original in self._originals.items():
            setattr(self.robot, name, original)
        if self._executor is not None:
            self._executor.shutdown(timeout_sec=1.0)
        if self._node is not None:
            self._node.destroy_node()
        return False

    def _guard(self, function):
        def guarded(*args, **kwargs):
            if self.requested.is_set():
                raise StopRequested()
            result = function(*args, **kwargs)
            if self.requested.is_set():
                raise StopRequested()
            return result
        return guarded

    def _listen(self) -> None:
        fd = sys.stdin.fileno()
        while not self._closing.is_set():
            ready, _, _ = select.select([fd], [], [], 0.1)
            if not ready:
                continue
            key = os.read(fd, 1).decode(errors='ignore').lower()
            if key in RUN_ALL_STOP_KEYS:
                self.request_stop()

    def request_stop(self) -> None:
        if self.requested.is_set():
            return
        self.requested.set()
        print('\n*** Stop key: stopping the robot and returning to the r menu ***', flush=True)
        if self._client is None:
            return
        try:
            from DSR_ROBOT2 import DR_SSTOP
            from dsr_msgs2.srv import MoveStop

            if not self._client.wait_for_service(timeout_sec=1.0):
                raise RuntimeError('move_stop service is unavailable')
            request = MoveStop.Request()
            request.stop_mode = DR_SSTOP
            future = self._client.call_async(request)
            self._executor.spin_until_future_complete(future, timeout_sec=3.0)
            response = future.result() if future.done() else None
            if response is None or not response.success:
                raise RuntimeError('no confirmation from move_stop')
        except Exception as error:  # noqa: BLE001
            print(f'Stop command not confirmed ({error}). Use the emergency stop if the robot is still moving.',
                  flush=True)


def run_all_steps(robot, index):
    """Run TASK_SEQUENCE 1..N in a row; x/ESC/space stops and returns. Return the step index to show next."""
    # 1번부터 끝까지 차례로 실행한다. 한 동작이라도 멈추거나 실패하면 거기서 끝내고 r 메뉴로 돌아간다.
    print(f'Run all {len(TASK_SEQUENCE)} steps in a row: ' + ' -> '.join(TASK_SEQUENCE))
    answer = input('Type y to start (anything else cancels): ').strip().lower()
    if answer != 'y':
        print('Cancelled; no robot command sent.')
        return index
    print('Press x, ESC or space at any time to stop the robot and return to the r menu.')
    with RunAllStopper(robot) as stopper:
        for number, name in enumerate(TASK_SEQUENCE):
            if stopper.requested.is_set():
                break
            index = number
            if not run_sequence_step(robot, number):
                break
        else:
            print(f'All {len(TASK_SEQUENCE)} steps completed.')
            return index
    print(f'Run all stopped at step {index + 1}/{len(TASK_SEQUENCE)}: {TASK_SEQUENCE[index]}. Back to the r menu.')
    return index


def print_task_steps(current):
    """Print the numbered task steps, marking the current one."""
    # 번호가 붙은 작업 동작 목록을 출력하고 현재 동작을 표시합니다.
    print('Task steps:')
    for number, name in enumerate(TASK_SEQUENCE, start=1):
        marker = '>' if number - 1 == current else ' '
        print(f'  {marker} {number}. {name}')
    print('Parts (enter the name to run only that part):')
    for name, description in SUB_STEPS.items():
        print(f'    {name} - {description}')


def run_task_sequence(robot, index):
    """Choose task steps to run until q; return the current step index."""
    # q를 누를 때까지 실행할 작업 동작을 골라 실행하고 현재 동작 번호를 반환합니다.
    # 번호나 이름을 입력하면 순서와 상관없이 그 동작을 바로 실행합니다.
    print('WARNING: choosing a step sends real robot motion commands.')
    print_task_steps(index)
    while True:
        print(
            f'Current step {index + 1}/{len(TASK_SEQUENCE)}: '
            f'{TASK_SEQUENCE[index]}'
        )
        choice = input(
            f'1-{len(TASK_SEQUENCE)} or name=run that step, a=run all 1-{len(TASK_SEQUENCE)} '
            '(x/ESC/space stops), y=run current, n=run next, p=run previous, l=list, q=back: '
        ).strip().lower()
        if choice == 'q':
            return index
        if choice == 'a':
            index = run_all_steps(robot, index)
            continue
        if choice == 'l':
            print_task_steps(index)
            continue
        if choice == 'y':
            run_sequence_step(robot, index)
        elif choice == 'n':
            if index + 1 >= len(TASK_SEQUENCE):
                print('No next task step.')
                continue
            index += 1
            run_sequence_step(robot, index)
        elif choice == 'p':
            if index == 0:
                print('No previous task step.')
                continue
            index -= 1
            run_sequence_step(robot, index)
        elif choice.isdigit() and 1 <= int(choice) <= len(TASK_SEQUENCE):
            index = int(choice) - 1
            run_sequence_step(robot, index)
        elif choice in TASK_SEQUENCE:
            index = TASK_SEQUENCE.index(choice)
            run_sequence_step(robot, index)
        elif choice in SUB_STEPS:
            run_named_step(robot, choice, 'part')
        else:
            print(
                f'Please enter 1-{len(TASK_SEQUENCE)}, a step or part name, '
                "'a', 'y', 'n', 'p', 'l', or 'q'."
            )


@contextmanager
def cap_vision_session(robot, enabled=True, preview=True, record=False):
    """Connect the wrist-camera cap handle vision used by cap_open."""
    # cap_open 에서 쓰는 손목 카메라 캡 손잡이 비전을 연결합니다 (모델은 첫 사용 때 불러옴).
    # preview=True 면 카메라 영상 위에 YOLO 검출을 그린 창(cap_vision)을 띄웁니다.
    vision = None
    if enabled:
        try:
            from robo_shot_bridge.cap_vision import CapHandleVision

            vision = robot.cap_vision = CapHandleVision(ROBOT_ID, preview=preview)
            if record:
                vision.start_recording()
        except Exception as error:  # noqa: BLE001 - 카메라 문제로 메뉴 전체가 죽지 않게
            print(f'Cap handle vision unavailable (cap_open will not run): {error}')
    try:
        yield vision
    finally:
        if vision is not None:
            robot.cap_vision = None
            vision.destroy()


def main():
    """Show the action menu, print the current position, or move home."""
    # 동작 메뉴를 표시하고, 현재 위치를 출력하거나 홈으로 이동합니다.
    args = parse_args()

    with robot_session(ROBOT_ID, ROBOT_MODEL) as robot, \
            cap_vision_session(robot,
                               enabled=args.action == 'menu',
                               preview=not args.no_preview,
                               record=args.record):
        speed_mode = 'slow'
        velocity = SLOW_VELOCITY
        acceleration = SLOW_ACCELERATION
        sequence_index = 0  # r 메뉴의 현재 작업 동작 번호

        def show_current_position():
            """Print the current joint and base Cartesian positions."""
            # 현재 관절 위치와 베이스 직교 좌표 위치를 출력합니다.
            current_joints = validate_position_values(
                robot.get_current_joint_positions(), 'Current joint position'
            )
            current_posx = validate_position_values(
                robot.get_current_cartesian_position(),
                'Current Cartesian position',
            )

            print(
                'Current joint positions (degrees): '
                f'{format_position_values(current_joints)}'
            )
            print(
                'Current base Cartesian position '
                f'(X/Y/Z mm, Rx/Ry/Rz degrees): '
                f'{format_position_values(current_posx)}'
            )

        def show_current_tool_configuration():
            """Print the current TCP, tool, flange, and tool configuration."""
            # 현재 TCP, 툴, 휀지 및 툴 설정 정보를 출력합니다.
            tcp_name = robot.get_current_tcp_name()
            tool_name = robot.get_current_tool_name()
            tcp_position = validate_position_values(
                robot.get_current_cartesian_position(),
                'Current TCP position',
            )
            flange_position = validate_position_values(
                robot.get_current_tool_flange_position(),
                'Current tool-flange position',
            )

            print(f'Current TCP name: {tcp_name or "(not selected)"}')
            print(f'Current Tool name: {tool_name or "(not selected)"}')
            print(
                'Current TCP position '
                f'(X/Y/Z mm, Rx/Ry/Rz degrees): '
                f'{format_position_values(tcp_position)}'
            )
            print(
                'Current tool-flange position '
                f'(X/Y/Z mm, Rx/Ry/Rz degrees): '
                f'{format_position_values(flange_position)}'
            )
            try:
                tool_configuration = robot.get_current_tool_configuration()
            except RuntimeError as error:
                print(f'Tool weight/CoG/inertia: unavailable ({error})')
                return
            print(f'Tool weight/CoG/inertia: {tool_configuration}')

        if args.action == 'status':
            show_current_position()
            return 0

        while True:
            if args.action == 'menu':
                print('Available commands:')
                print('  cp - Show current joint and Cartesian coordinates.')
                print('  ct - Show current TCP and Tool configuration.')
                print(
                    '  tcp - Select the active TCP shared with '
                    'realsense_scan.py.'
                )
                print(
                    '  h  - Check the home position and ask before moving if needed.'
                )
                print(
                    '  j  - Adjust a joint by degrees, e.g. j1 20 '
                    f'(max {MAX_JOINT_INCREMENT:g} per joint).'
                )
                print(
                    '  m  - Move to a poses.py Cartesian pose at '
                    '70/70 velocity/acceleration; on contact it stops '
                    'and backs off 5 mm with compliance control.'
                )
                print(
                    '  t  - Repeated task adjustment; inside, enter b=BASE '
                    'or t=TOOL to select the frame, then increments '
                    '(XYZ max 200 mm per axis, RXYZ max 90 degrees per axis); '
                    'on contact it stops and backs off 5 mm with '
                    'compliance control.'
                )
                print(
                    f'  i  - Toggle robot mode '
                    f'(current: {robot.get_robot_mode_name()}).'
                )
                print(
                    f'  Current speed: {speed_mode} '
                    f'(velocity={velocity}, acceleration={acceleration}).'
                )
                print('  s  - Set slow speed and acceleration (10/10).')
                print('  f  - Set fast speed and acceleration (80/80).')
                print(
                    '  g  - Toggle the RG2 gripper without confirmation '
                    '(reads the current state and does the opposite).'
                )
                print(
                    '  gs - Show RG2 feedback (width, grip detected) '
                    'over Modbus; no command is sent.'
                )
                print('  open  - Open the RG2 gripper.')
                print('  close - Close the RG2 gripper.')
                print(
                    '  r  - Task steps; inside, enter a step number or name '
                    'to run it any time, y/n/p for current/next/previous, '
                    'l=list, q=back.'
                )
                print('  q  - Exit without moving the robot.')
                while True:
                    choice = input(
                        'Choose an action '
                        '[cp/ct/tcp/h/j/m/t/i/f/s/g/gs/open/close/r/q]: '
                    ).strip().lower()
                    if choice in (
                        'cp', 'ct', 'tcp', 'h', 'j', 'm', 't', 'i', 'f',
                        's', 'g', 'gs', 'open', 'close', 'r', 'q'
                    ):
                        break
                    print(
                        "Please enter 'cp', 'ct', 'tcp', 'h', 'j', 'm', "
                        "'t', 'i', 'f', 's', 'g', 'gs', 'open', 'close', "
                        "'r', or 'q'."
                    )
                if choice == 'q':
                    return 0
            else:
                choice = 'h'

            if choice == 's':
                speed_mode = 'slow'
                velocity = SLOW_VELOCITY
                acceleration = SLOW_ACCELERATION
                print('Slow speed mode selected (velocity/acceleration: 10/10).')
                continue

            if choice == 'f':
                speed_mode = 'fast'
                velocity = FAST_VELOCITY
                acceleration = FAST_ACCELERATION
                print(
                    'Fast speed mode selected '
                    '(velocity/acceleration: 80/80).'
                )
                continue

            if choice == 'r':
                sequence_index = run_task_sequence(robot, sequence_index)
                continue

            if choice == 'cp':
                show_current_position()
                continue

            if choice == 'ct':
                show_current_tool_configuration()
                continue

            if choice == 'tcp':
                select_tcp(robot)
                continue

            if choice == 'j':
                adjust_joint_position(robot, velocity, acceleration)
                continue

            if choice == 'm':
                move_to_pose_constant(robot)
                continue

            if choice == 't':
                adjust_task_position(robot, velocity, acceleration)
                continue

            if choice == 'i':
                selected_mode = robot.toggle_robot_mode()
                print(f'{selected_mode.title()} mode selected.')
                continue

            if choice == 'g':
                # 실제 그리퍼 출력 상태를 읽어 반대 동작을 보냅니다.
                try:
                    was_open = robot.is_grip_open()
                except RuntimeError as error:
                    print(f'Cannot read the gripper state: {error}')
                    continue
                if was_open:
                    robot.grip_close()
                    action = 'close'
                else:
                    robot.grip_open()
                    action = 'open'
                print(
                    f'RG2 gripper was {"open" if was_open else "closed"}; '
                    f'{action} command sent.'
                )
                report_gripper_safety(robot)
                continue

            if choice == 'gs':
                # RG2 Modbus 피드백만 읽습니다 (명령 없음). 손잡이를 잡은 폭으로 CAP_GRIP_MIN_WIDTH_MM 을 맞춥니다.
                try:
                    print(f'RG2: {robot.read_gripper_state().describe()}')
                except RuntimeError as error:
                    print(f'Cannot read RG2 feedback: {error}')
                continue

            if choice in ('open', 'close'):
                if not confirm_action(
                    f'{choice.title()} the RG2 gripper? [y/n]: '
                ):
                    print('Cancelled; no gripper command sent.')
                    continue
                if choice == 'open':
                    robot.grip_open()
                else:
                    robot.grip_close()
                print(f'RG2 gripper {choice} command sent.')
                report_gripper_safety(robot)
                continue

            joints = validate_position_values(list(pose_constants.HOME), 'HOME')
            current_joints = validate_position_values(
                robot.get_current_joint_positions(), 'Current joint position'
            )
            print(
                'Current joint positions (degrees): '
                f'{format_position_values(current_joints)}'
            )
            if is_at_home_position(current_joints, joints):
                print(
                    'Robot is already at the home position; '
                    'no motion command sent.'
                )
                if args.action == 'menu':
                    continue
                return 0

            print('WARNING: This sends a real joint-space motion command.')
            print('Check the robot area is clear and the target pose is safe.')
            print(f'Robot: {ROBOT_ID}, model: {ROBOT_MODEL}')
            print(
                'Target joint positions from poses.py (degrees): '
                f'{format_position_values(joints)}'
            )
            print(f'Velocity/acceleration: {velocity}/{acceleration}')
            if not confirm_action('Move to the home position? [y/n]: '):
                print('Cancelled; no robot command sent.')
                if args.action == 'menu':
                    continue  # 메뉴에서는 취소해도 메뉴로 돌아간다
                return 1

            robot.move_joints(joints, velocity, acceleration)
            print('Move completed.')
            if args.action == 'menu':
                continue
            return 0


if __name__ == '__main__':
    raise SystemExit(main())
