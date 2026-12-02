"""ROS 2 motion interface for the Doosan M0609 robot."""
# 두산 M0609 로봇을 위한 ROS 2 모션 인터페이스입니다.

from contextlib import contextmanager
import math
import time

import numpy as np

from robo_shot_bridge import poses

COVER_START_VELOCITY = 70.0  # COVER_START로 이동할 때의 속도
COVER_START_ACCELERATION = 70.0  # COVER_START로 이동할 때의 가속도

# --- cap_open (캡 손잡이 잡고 돌려 빼기) ---
# TCP XY 평면에서 그리퍼 손가락이 닫히는 방향(도, TCP +X 기준). 실제 그리퍼에서 재서 맞출 것.
GRIPPER_FINGER_AXIS_DEG = 0.0
CAP_ROTATE_VELOCITY = 30.0  # TCP z축 회전 속도(도/s)
CAP_ROTATE_ACCELERATION = 30.0
CAP_UNSCREW_DEG = -90.0  # 잡은 뒤 TCP z축으로 돌려 푸는 각도(도). +90 으로 시험해 본 뒤 사용자 요청으로 -90 으로 되돌림
CAP_CONTACT_FORCE_N = 3.0  # (cap_close) 시작 대비 툴 Fz 가 이만큼 줄면(-z 반력) 접촉으로 본다(N)
CAP_OPEN_CONTACT_FORCE_N = 5.0  # (cap_open) 다가가는 모든 이동에서 툴 힘(x,y,z) 변화가 이 이상이면 멈추고 잡는다(N)
# 접근: 캡 앞 CAP_SLOW_ZONE_MM 까지는 빠르게, 그 안에서부터는 느리게 내려가며 접촉을 찾는다.
CAP_CLOSE_TCP_TO_CAP_MM = 50.0  # cap_close 시작 자세에서 캡이 주유구에 닿기까지 거리(mm). 50 이하면 빠른 구간 없음
CAP_SLOW_ZONE_MM = 50.0  # 캡 앞 이 거리(5cm)부터 느리게
CAP_FAST_APPROACH_VELOCITY = 50.0  # 빠른 접근 속도(mm/s)
CAP_FAST_APPROACH_ACCELERATION = 50.0
CAP_CONTACT_SEARCH_DISTANCE = 80.0  # 느린 구간에서 접촉을 찾으며 +z 로 나아갈 최대 거리(mm).
# 손가락은 손잡이 양옆으로 내려가 캡 면에 닿으므로 손잡이 윗면보다 약 20mm 더 간다 (실측 19mm). 느린 구간 + 30mm
CAP_CONTACT_SEARCH_VELOCITY = 5.0  # 접촉을 찾을 때 속도(mm/s)
CAP_CONTACT_SEARCH_ACCELERATION = 10.0
CAP_RETRACT_DISTANCE = 50.0  # 캡을 빼며 -z 로 물러날 거리(mm)
CAP_RETRACT_VELOCITY = 20.0
CAP_RETRACT_ACCELERATION = 20.0
# 카메라로 보며 접근: 지금 TCP 자세(기울기)는 그대로 두고, 멈춰서 재고 → (옆 보정 + rz + 앞으로 조금) 을 반복해
# 마지막에는 손잡이 중앙이 TCP 에 오도록 들어간다. 모든 이동은 힘을 보며 CAP_OPEN_CONTACT_FORCE_N 이상이면 멈춘다.
# 손잡이 위치는 깊이 영상으로 잰 손잡이 윗면 3D 점을 TCP 좌표로 바꿔 쓴다 (카메라는 TCP 보다 216mm 뒤, 옆으로 66mm).
CAP_SERVO_STEP_MM = 15.0  # 한 번 잰 뒤 +z 로 나아가는 최대 거리(mm). 작을수록 멈춰 재는 횟수가 늘어난다
CAP_SERVO_STOP_MM = 40.0  # 손잡이 윗면까지 이 거리에서 마지막으로 재고 보정한다 (더 가까우면 손가락에 가려 잘 못 본다)
CAP_SERVO_MAX_STEPS = 15
CAP_SERVO_SETTLE_TIME = 0.5  # 이동 뒤 멈춰서 흔들림이 가라앉길 기다린 다음 잰다(s)
CAP_SERVO_FINAL_CHECKS = 2  # 멈춤 거리에 온 뒤 제자리에서 다시 재서 보정하는 최대 횟수
CAP_SERVO_TOLERANCE_MM = 1.5  # 멈춤 거리에서 옆 오차가 이 안이면 보정 끝
CAP_SERVO_RZ_SIGN = 1.0  # 정렬 회전 방향. 실물 확인(+8° 돌려 보니 필요 회전이 8.7° 커짐): 계산값 그대로(1.0)가 맞다
# 그리퍼는 180° 대칭이라 rz 와 rz∓180° 는 같은 손가락 각도다. 짧은 쪽으로 돌린 뒤 캡이 안 보이면
# 반대쪽(180°)으로 돌려 카메라가 캡을 볼 수 있는 쪽을 고른다.
CAP_SERVO_FLIP_MIN_DEG = 5.0  # 직전 회전이 이 이상일 때만 "돌려서 놓쳤다"고 보고 반대쪽을 시도
CAP_SERVO_RZ_DEADBAND_DEG = 3.0  # 이보다 작은 rz 는 돌리지 않는다 (측정 흔들림)
CAP_SERVO_RZ_GAIN = 0.5  # 두 번째 측정부터 rz 는 이 비율만 돌린다 (거리마다 각도가 ±9° 흔들려 실측에서 왔다 갔다 함)
CAP_SERVO_RZ_MAX_STEP_DEG = 20.0  # 한 번에 돌리는 rz 최대(도). 방향이 틀렸을 때 크게 돌지 않게
CAP_SERVO_VELOCITY = 20.0  # 보며 접근할 때 이동 속도(mm/s)
CAP_SERVO_ACCELERATION = 20.0
# 마지막 진입: 손잡이 윗면을 지나 캡 면에 닿을 때까지(힘 5N) 들어가고, 닿으면 조금 물러나서 잡는다.
# 윗면 + 6mm(손잡이 중앙 추정)에서 잡았더니 손가락이 캡 앞에서 닫혔다 (툴 z 방향 거리 추정 오차 / TCP 가 손가락 끝이 아님).
# 처음 실행에서 캡 면 접촉은 윗면 +19mm 였다.
CAP_GRIP_MAX_PAST_TOP_MM = 25.0  # 손잡이 윗면을 지나 더 들어갈 최대 거리(mm). 이 안에서 캡 면에 닿으면 멈춘다
CAP_CONTACT_BACKOFF_MM = 5.0  # 캡 면에 닿으면 이만큼 물러나서 잡는다 (누른 채로 잡지 않게). 2 → 5mm (사용자 요청)
CAP_FINAL_APPROACH_VELOCITY = 8.0  # 마지막 보정 뒤 캡 면까지 들어가는 속도(mm/s)
CAP_FINAL_APPROACH_ACCELERATION = 10.0
# 카메라 양쪽 보기: 시작할 때 손잡이를 재고 → 손목(J6)을 180° 돌려 반대편에서 또 잰다.
# 카메라는 TCP 에 붙어 있어 TF 오차는 TCP 좌표에서 늘 같은 편향으로 나오고, 180° 돌리면 실제 위치만 부호가 바뀐다
# → 두 측정의 평균 = 편향. 실측: 한쪽에서 (0, 0)에 맞춘 손잡이가 반대편에서 (-16.2, -27.8)mm → 편향 약 16mm.
# 정렬은 반대편(돌린 쪽)에서 편향을 뺀 값으로 한다. 그리퍼는 180° 대칭이라 손가락 각도는 같다.
CAP_VIEW_BOTH_SIDES = False  # 손-눈 보정(app/robot/config/camera_hand_eye.yaml) 뒤로는 끔. 보정을 의심할 때 켜서 편향 확인
# 정렬은 손목을 180° 돌린 반대편(B쪽)에서 본다. 시작 자세(A쪽)에서는 열린 주유구 문이 카메라를 가린다.
CAP_ALIGN_FROM_FLIPPED_SIDE = True
# 돌리기 전에 TCP 를 손잡이 축 위로 옮긴다. 손잡이가 TCP 축에서 떨어져 있으면 180° 돌 때 카메라(TCP 에서 옆으로 83mm)가
# 손잡이에서 멀어져 놓친다 (실물: COVER_START 에서 바로 돌았더니 캡이 화면 밖으로 나가 멈춤).
CAP_FLIP_CENTER_TOLERANCE_MM = 5.0  # 손잡이가 TCP 축에서 이보다 멀면 먼저 옆으로 옮긴 뒤 돈다
# 캡 박스 먼저: 손잡이가 일부 가려지면 손잡이 모델은 못 찾아도 캡 박스(fuel_cap_attached)는 보인다.
# 시작할 때 캡 박스 중심 위로 TCP 를 옮기고, 접근 중 손잡이를 놓치면 캡 박스로 옆 보정 + 전진하며 손잡이를 다시 찾는다.
CAP_BOX_FIRST = True
CAP_BOX_CENTER_MAX_STEPS = 3  # 시작할 때 캡 박스 중심으로 옮기는 최대 횟수
# 카메라를 둘 쪽(B쪽)을 베이스 기준 방향으로 정한다 (TCP 에서 카메라 쪽 방향, 단위 벡터).
# 시작 자세 기준 "180° 반대"로 정하면 시작 자세마다 달라진다 (실물: COVER_START(rz 81°)에서 시작하니 카메라가 아래쪽으로
# 가서 들어갈 때 주유구 문에 가려 안 보였다). 값 = 실물에서 잘 보이며 잡았던 자세(rz 177.4°)의 카메라 방향.
# 손가락 각도가 같은 두 회전(rz, rz±180°) 중 카메라가 이 방향에 더 가까워지는 쪽을 고른다.
CAP_CAMERA_SIDE_BASE = (0.418, -0.846, 0.331)
CAP_JOINT6_LIMIT_DEG = 355.0  # J6 한계(±360°) 안쪽 여유
CAP_FLIP_JOINT_VELOCITY = 20.0  # J6 180° 회전 속도(도/s)
CAP_FLIP_JOINT_ACCELERATION = 20.0
CAP_MAX_CAMERA_BIAS_MM = 30.0  # 편향이 이보다 크면 측정 사이 무언가 움직인 것으로 보고 멈춘다
CAP_GRIP_TRIM_MM = (0.0, 0.0)  # 잡는 위치 실측 보정 (TCP x, y mm). 손가락이 손잡이 옆으로 치우치면 맞춘다
# 접촉 뒤 순응 제어 강성 (x, y, z: N/m, rx, ry, rz: Nm/rad). 돌릴 때 손잡이에 맞춰 밀리도록 낮게 둔다.
CAP_COMPLIANCE_STIFFNESS = (1500.0, 1500.0, 1500.0, 100.0, 100.0, 100.0)
CAP_COMPLIANCE_SETTLE_TIME = 0.5  # 순응 제어를 켠 뒤 안정되길 기다리는 시간(s)
# 잡기 확인 (RG2 Modbus 피드백, rg2_feedback.py). 그리퍼를 닫은 뒤 손가락이 손잡이에 막혀 멈췄는지 본다.
# 빈 채로 닫으면 폭 약 0.7mm (2026-12-02 실측). 손잡이를 잡으면 손잡이 두께만큼 벌어진 채로 멈추고 grip detected 가 켜진다.
CAP_GRIP_CHECK_ENABLED = True  # False 면 잡기 확인을 건너뛴다 (예전 동작)
CAP_GRIP_MIN_WIDTH_MM = 3.0  # 닫은 뒤 폭이 이보다 작으면 빈손으로 본다. compare_gripper_width.py 로 잰 손잡이 폭보다 작게
CAP_GRIP_BUSY_TIMEOUT = 2.0  # 손가락이 멈출 때까지(busy 꺼짐) 기다리는 최대 시간(s)
# --- cap_store (뺀 캡을 들고 거치대로) ---
# 1) COVER_START 로 직선 복귀. 방향은 J6 한계(CAP_JOINT6_LIMIT_DEG) 안에서 돌 수 있는 만큼만 맞춘다
# 2) 베이스 +z 로 CAP_STORE_LIFT_MM 올라간 뒤, 그 자리에서 방향만 poses.CAP_STORE_VIEW 의 방향으로 돌리고,
#    poses.CAP_STORE_VIEW 로 직선으로 내려온다
# 3) poses.CAP_STORE_HOLDER(손으로 맞춘 거치대 바로 위 자세)의 기울기로 바꾸며 그 자세에서 툴 -z 로 CAP_STORE_ENTER_MM
#    물러난 곳까지 가고, 거기서 툴 +z 로 곧게 들어가 CAP_STORE_HOLDER 에 닿는다 (힘 변화 감시)
#    더 멀리서 곧게 들어가면 팔이 닿지 않는다 (실측 IK: 툴 -z 로 60mm 까지는 J3 19° 이상, 90mm 부터 해 없음)
CAP_STORE_LIFT_MM = 200.0  # COVER_START 에서 베이스 +z 로 올라갈 거리(mm)
CAP_STORE_VIEW_VELOCITY = 30.0  # 올라가기·제자리 회전·내려오기·들어갈 자리로 가기 속도(mm/s, 도/s)
CAP_STORE_VIEW_ACCELERATION = 30.0
CAP_STORE_ENTER_MM = 50.0  # CAP_STORE_HOLDER 기울기 그대로 툴 +z 로 곧게 들어가는 거리(mm)
CAP_STORE_ENTER_VELOCITY = 20.0  # 곧게 들어갈 때 속도(mm/s)
CAP_STORE_ENTER_ACCELERATION = 20.0
CAP_STORE_CONTACT_FORCE_N = 8.0  # 들어가는 중 툴 힘 변화가 이 이상이면 멈춘다(N)

# --- TCP 자동 전환 ---
# 저장된 자세(COVER_START 등)는 GRIPPER_TCP 기준이다. TCP 가 풀린 채(컨트롤러 리셋 등) 이동하면 플랜지가 그 자리로 가서 충돌한다.
# 규칙:
#   그리퍼 단계(cover_open, cap_open, cap_store, pump_pick 시작, cap_pick, cap_close, cover_close)는 GRIPPER_TCP 로 자동 전환.
#     단 지금 PUMP_TCP 면 펌프를 쥐고 있을 수 있으니 바꾸지 않고 멈춘다 (PUMP → GRIPPER 는 pump_place 에서 놓은 걸 확인한 뒤에만).
#   pump_pick: 펌프를 확실히 잡았다(RG2 grip detected + 폭)고 판단될 때만 PUMP_TCP 로 바꾼다.
#   pump_fuel: PUMP_TCP 여야 한다 (아니면 멈춤. 자동으로 바꾸지 않음).
#   pump_place: PUMP_TCP 로 시작 → 펌프를 놓고 뒤로 뺀 뒤 확실히 놓았다(grip detected 꺼짐)고 판단되면 GRIPPER_TCP 로 바꾼다.
GRIPPER_TCP = 'GripperDA_v1'
PUMP_TCP = 'Pump'
PUMP_GRIP_MIN_WIDTH_MM = 3.0  # 펌프 손잡이를 잡았다고 볼 최소 폭(mm). compare_gripper_width / robot_control gs 로 재서 맞출 것
FORCE_BASELINE_SAMPLES = 10  # 접촉 기준 Fz 를 잡을 때 평균낼 샘플 수
FORCE_SAMPLE_INTERVAL = 0.05  # 힘 읽기 간격(s)



def format_pose(values) -> str:
    """Format six pose or joint values for logs."""
    return '[' + ', '.join(f'{v:.2f}' for v in values) + ']'


class DoosanMotion:
    """Provide position queries and Doosan mode, motion, and gripper commands."""
# 위치 조회와 두산 로봇 모드, 모션, 그리퍼 명령을 제공합니다.

    def __init__(
        self,
        get_current_posj,
        get_current_posx,
        movej,
        movel,
        movec,
        amovel,
        amovec,
        check_motion,
        mwait,
        set_digital_output,
        wait,
        on,
        off,
        base_reference,
        tool_reference,
        set_robot_mode,
        manual_mode,
        autonomous_mode,
        relative_motion_mode,
        get_robot_mode,
        node,
    ):
        """Store Doosan API functions and ROS state for later use."""
        # 나중에 사용할 두산 API 함수와 ROS 상태를 저장합니다.
        self.node = node
        self._get_current_posj = get_current_posj
        self._get_current_posx = get_current_posx
        self._movej = movej
        self._movel = movel
        self._movec = movec
        self._amovel = amovel
        self._amovec = amovec
        self._check_motion = check_motion
        self._mwait = mwait
        self._set_digital_output = set_digital_output
        self._wait = wait
        self._on = on
        self._off = off
        self._base_reference = base_reference
        self._tool_reference = tool_reference
        self._set_robot_mode = set_robot_mode
        self._manual_mode = manual_mode
        self._autonomous_mode = autonomous_mode
        self._relative_motion_mode = relative_motion_mode
        self._get_robot_mode = get_robot_mode
        # 캡 손잡이 비전 (cap_vision.CapHandleVision). 만든 쪽에서 넣어 준다. 없으면 cap_open 은 실행되지 않는다.
        self.cap_vision = None
        # 카메라 편향 (TCP x, y mm). 양쪽(180°)에서 잰 손잡이 위치의 평균 = TF 오차로 생긴 편향. 측정값에서 뺀다.
        self.cap_camera_bias_mm = (0.0, 0.0)
        # cap_open 중 손잡이 각도로 손가락을 이미 맞췄는지 (캡 박스만 보고 들어가도 되는지)
        self.cap_handle_aligned = False
        # RG2 Modbus 피드백 (읽기 전용). 첫 읽기 때 연결한다.
        from robo_shot_bridge.rg2_feedback import RG2Feedback

        self.rg2 = RG2Feedback()

    def set_manual_mode(self) -> None:
        """Switch the robot controller to manual mode."""
        # 로봇 컨트롤러를 수동 모드로 전환합니다.
        result = self._set_robot_mode(self._manual_mode)
        if result != 0:
            raise RuntimeError(
                f'Setting manual mode failed with result {result}.'
            )

    def set_autonomous_mode(self) -> None:
        """Switch the robot controller to autonomous mode."""
        # 로봇 컨트롤러를 자율 모드로 전환합니다.
        result = self._set_robot_mode(self._autonomous_mode)
        if result != 0:
            raise RuntimeError(
                f'Setting autonomous mode failed with result {result}.'
            )

    def get_robot_mode_name(self) -> str:
        """Return the current robot mode name."""
        # 현재 로봇 모드의 이름을 반환합니다.
        mode = self._get_robot_mode()
        if mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if mode == self._manual_mode:
            return 'manual'
        if mode == self._autonomous_mode:
            return 'autonomous'
        return f'unknown ({mode})'

    def toggle_robot_mode(self) -> str:
        """Toggle between manual and autonomous mode."""
        # 수동 모드와 자율 모드를 서로 전환합니다.
        mode = self._get_robot_mode()
        if mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if mode == self._manual_mode:
            self.set_autonomous_mode()
            return 'autonomous'
        if mode == self._autonomous_mode:
            self.set_manual_mode()
            return 'manual'
        raise RuntimeError(f'Cannot toggle unknown robot mode: {mode}')

    def require_autonomous_mode(self) -> None:
        """Require autonomous mode before an operation can continue."""
        # 작업을 계속하기 전에 자율 모드인지 확인합니다.
        mode = self._get_robot_mode()
        if mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if mode != self._autonomous_mode:
            raise RuntimeError(
                'Scan arc requires autonomous mode. Switch the robot to '
                'autonomous mode and run again.'
            )

    def is_motion_idle(self):
        """Return whether the controller reports no motion in progress."""
        # 컨트롤러가 현재 움직이고 있지 않은지(유휴 상태인지) 반환합니다.
        from DSR_ROBOT2 import DR_STATE_IDLE

        status = self._check_motion()
        if status < 0:
            raise RuntimeError('Could not read the robot motion state.')
        return status == DR_STATE_IDLE

    def get_current_joint_positions(self):
        """Get the six current joint positions."""
        # 현재 6축 관절 위치를 조회합니다.
        positions = self._get_current_posj()
        if positions == -1:
            raise RuntimeError('Could not read the robot joint position.')
        return list(positions)

    def get_current_cartesian_position(self):
        """Get the current base-referenced Cartesian position."""
        # 현재 베이스 좌표계를 기준으로 한 직교 좌표 위치를 조회합니다.
        result = self._get_current_posx(ref=self._base_reference)
        if (
            not isinstance(result, tuple)
            or len(result) != 2
            or result[0] is None
        ):
            raise RuntimeError('Could not read the current Cartesian position.')
        return list(result[0])

    def inverse_kinematics(self, position, solution_space=0):
        """Calculate six joint values for a requested TCP pose."""
        # 요청된 TCP 자세에 대응하는 6축 관절 값을 역기구학으로 계산합니다.
        from DSR_ROBOT2 import ikin

        result = ikin(
            position,
            solution_space,
            ref=self._base_reference,
        )
        if result is None:
            raise RuntimeError(
                'No inverse-kinematics solution for the requested TCP pose.'
            )
        if isinstance(result, (int, float)):
            if result == -1:
                raise RuntimeError(
                    'No inverse-kinematics solution for the requested TCP pose.'
                )
        if hasattr(result, 'tolist'):
            result = result.tolist()
        if isinstance(result, tuple):
            result = list(result)
        if not isinstance(result, list) or len(result) != 6:
            raise RuntimeError(
                'Invalid inverse-kinematics result.'
            )
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            for value in result
        ):
            raise RuntimeError(
                'Invalid inverse-kinematics joint values.'
            )
        return list(result)

    def get_current_tcp_name(self) -> str:
        """Get the name of the currently selected TCP."""
        # 현재 선택된 TCP의 이름을 조회합니다.
        from DSR_ROBOT2 import get_tcp

        name = get_tcp()
        if name == -1:
            raise RuntimeError('Could not read the current TCP name.')
        return str(name)

    def set_tcp(self, name: str) -> None:
        """Select a TCP in manual mode and restore the prior mode."""
        # 등록된 TCP를 선택하고 실제 활성화 여부를 확인합니다.
        if not name:
            raise ValueError('TCP name must not be empty.')

        if self.get_current_tcp_name() == name:
            return

        original_mode = self._get_robot_mode()
        if original_mode == -1:
            raise RuntimeError('Could not read the current robot mode.')
        if original_mode not in (self._manual_mode, self._autonomous_mode):
            raise RuntimeError(
                f'Cannot select a TCP in robot mode {original_mode}.'
            )

        motion_status = self._check_motion()
        if motion_status < 0:
            raise RuntimeError('Could not read the robot motion state.')
        if motion_status != 0:
            raise RuntimeError(
                'Cannot select a TCP while robot motion is active '
                f'(status {motion_status}).'
            )

        restore_autonomous_mode = original_mode == self._autonomous_mode
        operation_error = None
        try:
            if restore_autonomous_mode:
                self.set_manual_mode()
                if self._get_robot_mode() != self._manual_mode:
                    raise RuntimeError(
                        'Robot did not enter manual mode for TCP selection.'
                    )

            from DSR_ROBOT2 import set_tcp

            result = set_tcp(name)
            if result != 0:
                raise RuntimeError(
                    f'Selecting TCP {name!r} failed with result {result}.'
                )
            current_name = self.get_current_tcp_name()
            if current_name != name:
                raise RuntimeError(
                    f'TCP selection did not take effect: requested {name!r}, '
                    f'but the active TCP is {current_name!r}.'
                )
        except RuntimeError as error:
            operation_error = error
        finally:
            if restore_autonomous_mode:
                try:
                    self.set_autonomous_mode()
                    restored_mode = self._get_robot_mode()
                    if restored_mode != original_mode:
                        raise RuntimeError(
                            'Autonomous mode was requested, but the robot '
                            f'mode is {restored_mode}.'
                        )
                except RuntimeError as error:
                    if operation_error is not None:
                        raise RuntimeError(
                            f'{operation_error} Also failed to restore '
                            f'autonomous mode: {error}'
                        ) from error
                    raise

        if operation_error is not None:
            raise operation_error

        restored_mode = self._get_robot_mode()
        if restored_mode != original_mode:
            raise RuntimeError(
                'TCP changed, but the original robot mode was not restored '
                f'(expected {original_mode}, got {restored_mode}).'
            )

    def set_tool(self, name: str) -> None:
        """Select a registered Tool profile and verify that it became active."""
        # 등록된 Tool 프로필을 선택하고 실제 활성화 여부를 확인합니다.
        if not name:
            raise ValueError('Tool name must not be empty.')

        from DSR_ROBOT2 import set_tool

        result = set_tool(name)
        if result != 0:
            raise RuntimeError(
                f'Selecting Tool {name!r} failed with result {result}.'
            )
        current_name = self.get_current_tool_name()
        if current_name != name:
            raise RuntimeError(
                f'Tool selection did not take effect: requested {name!r}, '
                f'but the active Tool is {current_name!r}.'
            )

    def get_current_tool_name(self) -> str:
        """Get the name of the currently selected tool."""
        # 현재 선택된 툴의 이름을 조회합니다.
        from DSR_ROBOT2 import get_tool

        name = get_tool()
        if name == -1:
            raise RuntimeError('Could not read the current tool name.')
        return str(name)

    def get_tool_force(self):
        """Read the six-axis force and torque in the active tool frame."""
        # 활성 툴 좌표계 기준 6축 힘과 토크를 읽습니다.
        from DSR_ROBOT2 import get_tool_force

        result = get_tool_force(ref=self._tool_reference)
        if result == -1:
            raise RuntimeError('Could not read the tool force/torque.')
        if not isinstance(result, (list, tuple)) or len(result) != 6:
            raise RuntimeError(
                'The tool force/torque API returned an invalid result.'
            )

        values = []
        for value in result:
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise RuntimeError(
                    'The tool force/torque API returned a non-finite value.'
                )
            values.append(float(value))
        return values

    def get_current_tool_flange_position(self):
        """Get the current tool-flange position."""
        # 현재 툴-플랜지 위치를 조회합니다.
        from DSR_ROBOT2 import get_current_tool_flange_posx

        result = get_current_tool_flange_posx(ref=self._base_reference)
        if isinstance(result, tuple) and len(result) == 2:
            result = result[0]
        if isinstance(result, list):
            result = list(result)
        elif isinstance(result, tuple):
            result = list(result)
        else:
            result = None
        if result is None or len(result) != 6:
            raise RuntimeError(
                'Could not read the current tool-flange position.'
            )
        return list(result)

    def get_current_tool_configuration(self):
        """Report that Tool weight, CoG, and inertia cannot be queried."""
        # 툴 중량, 무게중심, 관성 정보를 조회할 수 없음을 알립니다.
        raise RuntimeError(
            'The connected Doosan ROS API does not expose a getter for '
            'the current Tool weight, center-of-gravity, or inertia.'
        )

    def move_joints(self, joints, velocity, acceleration):
        """Move synchronously to the requested joint positions."""
        # 요청된 관절 위치로 동기 방식의 관절 모션을 수행합니다.
        result = self._movej(joints, vel=velocity, acc=acceleration)
        if result != 0:
            raise RuntimeError(f'movej failed with result {result}.')
        self._mwait()

    def start_joint_position(self, joints, velocity, acceleration):
        """Start an asynchronous joint-position motion."""
        # 비동기 관절 위치 모션을 시작합니다.
        from DSR_ROBOT2 import amovej

        result = amovej(joints, vel=velocity, acc=acceleration)
        if result != 0:
            raise RuntimeError(f'amovej failed with result {result}.')

    def move_task_position(self, position, velocity, acceleration):
        """Move synchronously to a base-referenced task position."""
        # 베이스 좌표계 기준 작업 위치로 동기 방식의 직선 모션을 수행합니다.
        result = self._movel(
            position,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'movel failed with result {result}.')
        self._mwait()

    def move_tool_relative_position(self, increments, velocity, acceleration):
        """Move by a relative task offset in the active tool frame."""
        # 활성 툴 좌표계 기준의 상대 작업 증분만큼 이동합니다.
        result = self._movel(
            increments,
            vel=velocity,
            acc=acceleration,
            ref=self._tool_reference,
            mod=self._relative_motion_mode,
        )
        if result != 0:
            raise RuntimeError(
                f'Tool-relative movel failed with result {result}.'
            )
        self._mwait()

    def move_task_arc(self, via, endpoint, velocity, acceleration):
        """Move synchronously through an arc defined by via and endpoint poses."""
        # 중간 자세와 끝 자세로 정의된 원호 모션을 동기 방식으로 수행합니다.
        result = self._movec(
            via,
            endpoint,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'movec failed with result {result}.')
        self._mwait()

    def start_task_position(self, position, velocity, acceleration):
        """Start an asynchronous task-position motion."""
        # 비동기 작업 위치 모션을 시작합니다.
        result = self._amovel(
            position,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'amovel failed with result {result}.')

    def start_task_arc(self, via, endpoint, velocity, acceleration):
        """Start an asynchronous arc motion."""
        # 비동기 원호 모션을 시작합니다.
        result = self._amovec(
            via,
            endpoint,
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'amovec failed with result {result}.')

    def start_task_compliance(self, stiffness):
        """Enable task-space compliance control with the given stiffness."""
        # 지정한 강성으로 작업 공간 순응 제어를 켭니다 (외력에 스프링처럼 밀림).
        from DSR_ROBOT2 import task_compliance_ctrl

        result = task_compliance_ctrl(stx=[float(value) for value in stiffness])
        if result != 0:
            raise RuntimeError(
                f'Enabling compliance control failed with result {result}.'
            )

    def release_compliance(self):
        """Turn compliance control off and return to normal position control."""
        # 순응 제어를 끄고 일반 위치 제어로 돌아갑니다.
        from DSR_ROBOT2 import release_compliance_ctrl

        result = release_compliance_ctrl()
        if result != 0:
            raise RuntimeError(
                f'Releasing compliance control failed with result {result}.'
            )

    def wait_for_motion(self, on_poll=None):
        """Wait until asynchronous motion starts and becomes idle.

        Returns True if motion was seen, False if it never started.
        """
        # 비동기 모션이 시작된 뒤 유휴 상태가 될 때까지 대기합니다.
        # 모션이 실제로 시작됐으면 True, 2초 안에 시작되지 않았으면 False를 반환합니다.
        from DSR_ROBOT2 import DR_STATE_IDLE

        start_deadline = time.monotonic() + 2.0
        motion_started = False
        while True:
            status = self._check_motion()
            if status < 0:
                raise RuntimeError('Could not read the robot motion state.')
            if status != DR_STATE_IDLE:
                motion_started = True
            elif motion_started or time.monotonic() >= start_deadline:
                return motion_started

            if on_poll is not None:
                on_poll()
            time.sleep(0.05)

    def stop_motion(self):
        """Request a controller stop through the ROS motion-stop service."""
        # ROS 모션 정지 서비스를 통해 컨트롤러 정지를 요청합니다.
        import rclpy
        from DSR_ROBOT2 import DR_SSTOP
        from dsr_msgs2.srv import MoveStop

        client = self.node.create_client(
            MoveStop, 'dsr_controller2/motion/move_stop'
        )
        try:
            if not client.wait_for_service(timeout_sec=1.0):
                raise RuntimeError(
                    'Robot motion stop service is unavailable. '
                    'Use the robot emergency stop if motion continues.'
                )

            request = MoveStop.Request()
            request.stop_mode = DR_SSTOP
            future = client.call_async(request)
            rclpy.spin_until_future_complete(
                self.node, future, timeout_sec=3.0
            )
            if not future.done():
                raise TimeoutError(
                    'Timed out waiting for the robot motion stop response. '
                    'Use the robot emergency stop if motion continues.'
                )
            response = future.result()
            if response is None or not response.success:
                raise RuntimeError(
                    'Robot motion stop was rejected. '
                    'Use the robot emergency stop if motion continues.'
                )
        finally:
            self.node.destroy_client(client)

    def rotate_base_yaw(self, angle, velocity, acceleration):
        """Rotate the base yaw by a relative angle."""
        # 베이스 좌표계의 방향을 상대 각도만큼 회전합니다.
        result = self._movel(
            [0.0, 0.0, 0.0, 0.0, 0.0, angle],
            vel=velocity,
            acc=acceleration,
            ref=self._base_reference,
            mod=self._relative_motion_mode,
        )
        if result != 0:
            raise RuntimeError(f'Base yaw rotation failed with result {result}.')
        self._mwait()

    def _grip(self, close: bool) -> None:
        """Set both gripper digital outputs and wait briefly."""
        # 그리퍼의 두 디지털 출력 값을 설정하고 잠시 대기합니다.
        output_values = (
            (1, self._on if close else self._off),
            (2, self._off if close else self._on),
        )
        for output, value in output_values:
            result = self._set_digital_output(output, value)
            if result != 0:
                raise RuntimeError(
                    f'Setting gripper digital output {output} failed '
                    f'with result {result}.'
                )
        self._wait(1.5)

    def grip_close(self) -> None:
        """Close the RG2 gripper."""
        # RG2 그리퍼를 닫습니다.
        self._grip(True)

    def grip_open(self) -> None:
        """Open the RG2 gripper."""
        # RG2 그리퍼를 엽니다.
        self._grip(False)

    def is_grip_open(self) -> bool:
        """Return whether the gripper digital outputs are in the open state."""
        # 그리퍼 디지털 출력 1·2가 열림 상태(1=OFF, 2=ON)인지 확인합니다.
        from DSR_ROBOT2 import get_digital_output

        values = []
        for output in (1, 2):
            value = get_digital_output(output)
            if value == -1:
                raise RuntimeError(
                    f'Reading gripper digital output {output} failed.'
                )
            values.append(value)
        return values[0] == self._off and values[1] == self._on

    def read_gripper_state(self):
        """Return the RG2 Modbus feedback (rg2_feedback.RG2State)."""
        return self.rg2.read()

    def check_grip(self, min_width_mm: float = CAP_GRIP_MIN_WIDTH_MM):
        """Wait for the fingers to stop, then return (gripped, RG2State).

        gripped = RG2 grip-detected bit is on and the width is at least min_width_mm.
        Raises rg2_feedback.RG2FeedbackError when the gripper cannot be read.
        """
        # 손가락이 멈출 때까지(busy 꺼짐) 기다린 뒤, grip detected 비트와 폭으로 실제로 잡았는지 판단합니다.
        deadline = time.monotonic() + CAP_GRIP_BUSY_TIMEOUT
        state = self.rg2.read()
        while state.busy and time.monotonic() < deadline:
            time.sleep(FORCE_SAMPLE_INTERVAL)
            state = self.rg2.read()
        gripped = state.grip_detected and not state.busy and state.width_mm >= min_width_mm
        return gripped, state

    def ensure_gripper_tcp(self) -> None:
        """Select GRIPPER_TCP unless the pump TCP is active (the pump may still be held)."""
        # 그리퍼 단계 시작: TCP 가 GRIPPER_TCP 가 아니면 자동으로 바꿉니다. PUMP_TCP 면 펌프를 쥐고 있을 수 있어 멈춥니다.
        current = self.get_current_tcp_name()
        if current == GRIPPER_TCP:
            return
        if current == PUMP_TCP:
            raise RuntimeError(
                f'Active TCP is {PUMP_TCP!r}: the pump may still be held. Run pump_place first '
                f'(it switches back to {GRIPPER_TCP!r} after releasing the pump), or select the TCP manually.'
            )
        print(f'Active TCP is {current or "(not selected)"}; selecting {GRIPPER_TCP!r}.', flush=True)
        self.set_tcp(GRIPPER_TCP)

    def require_pump_tcp(self) -> None:
        """Raise unless PUMP_TCP is active (it is only selected after pump_pick confirms the grip)."""
        current = self.get_current_tcp_name()
        if current != PUMP_TCP:
            raise RuntimeError(
                f'Active TCP is {current or "(not selected)"}, not {PUMP_TCP!r}. '
                f'{PUMP_TCP!r} is selected only after pump_pick confirms the pump is gripped.'
            )

    def switch_to_pump_tcp_after_grip(self) -> None:
        """Select PUMP_TCP only if the RG2 confirms the pump is gripped."""
        # pump_pick 마지막: 펌프를 확실히 잡았을 때만 TCP 를 Pump 로 바꿉니다.
        gripped, state = self.check_grip(PUMP_GRIP_MIN_WIDTH_MM)
        print(f'Pump grip check: {state.describe()}', flush=True)
        if not gripped:
            raise RuntimeError(
                f'Pump not gripped ({state.describe()}; need grip detected and width >= '
                f'{PUMP_GRIP_MIN_WIDTH_MM:g} mm). Keeping TCP {GRIPPER_TCP!r}.'
            )
        self.set_tcp(PUMP_TCP)
        print(f'Pump gripped; TCP switched to {PUMP_TCP!r}.', flush=True)

    def switch_to_gripper_tcp_after_release(self) -> None:
        """Select GRIPPER_TCP only if the RG2 confirms nothing is gripped any more."""
        # pump_place 마지막 (펌프를 놓고 뒤로 뺀 뒤): 확실히 놓았을 때만 TCP 를 그리퍼로 바꿉니다.
        _, state = self.check_grip(0.0)
        print(f'Pump release check: {state.describe()}', flush=True)
        if state.grip_detected or state.busy:
            raise RuntimeError(
                f'Pump release not confirmed ({state.describe()}). Keeping TCP {PUMP_TCP!r}.'
            )
        self.set_tcp(GRIPPER_TCP)
        print(f'Pump released; TCP switched to {GRIPPER_TCP!r}.', flush=True)

    def cover_open(self) -> None:
        """Open the fuel-door cover."""
        # 주유구 커버를 엽니다.
        self.ensure_gripper_tcp()
        # 그리퍼가 열려 있으면 먼저 닫습니다 (cover_open에서만 확인).
        if self.is_grip_open():
            self.grip_close()
        # poses.py의 COVER_START 자세로 먼저 직선 이동합니다.
        result = self._movel(
            poses.COVER_START,
            vel=COVER_START_VELOCITY,
            acc=COVER_START_ACCELERATION,
            ref=self._base_reference,
        )
        if result != 0:
            raise RuntimeError(f'movel to COVER_START failed with result {result}.')
        self._mwait()
        raise NotImplementedError(
            'Fuel-door cover motion is not implemented; '
            'calibrated poses are required.'
        )

    def start_tool_relative_position(self, increments, velocity, acceleration):
        """Start an asynchronous relative motion in the active tool frame."""
        # 활성 툴 좌표계 기준 상대 이동을 비동기로 시작합니다.
        result = self._amovel(
            increments,
            vel=velocity,
            acc=acceleration,
            ref=self._tool_reference,
            mod=self._relative_motion_mode,
        )
        if result != 0:
            raise RuntimeError(
                f'Tool-relative amovel failed with result {result}.'
            )

    def read_force_baseline(self, samples=FORCE_BASELINE_SAMPLES):
        """Average the tool-frame force while the robot is still."""
        # 로봇이 멈춰 있을 때 툴 좌표계 힘(Fx, Fy, Fz)의 평균을 구합니다.
        readings = []
        for index in range(samples):
            readings.append(self.get_tool_force()[:3])
            if index + 1 < samples:
                time.sleep(FORCE_SAMPLE_INTERVAL)
        return [sum(r[axis] for r in readings) / samples for axis in range(3)]

    def move_tool_z_until_contact(self, distance, velocity, acceleration,
                                  force_drop):
        """Move +z in the tool frame until tool Fz drops by force_drop (N).

        Returns the Fz change at contact. Raises RuntimeError without contact.
        """
        # 툴 좌표계 +z 로 나아가다 Fz 가 시작보다 force_drop(N) 만큼 줄면(반력) 멈춥니다.
        from DSR_ROBOT2 import DR_STATE_IDLE

        baseline_fz = self.read_force_baseline()[2]
        self.start_tool_relative_position(
            [0.0, 0.0, distance, 0.0, 0.0, 0.0], velocity, acceleration
        )
        start_deadline = time.monotonic() + 2.0
        motion_started = False
        try:
            while True:
                change = self.get_tool_force()[2] - baseline_fz
                if change <= -force_drop:
                    self.stop_motion()
                    self.wait_for_motion()
                    return change
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    motion_started = True
                elif motion_started or time.monotonic() >= start_deadline:
                    break
                time.sleep(FORCE_SAMPLE_INTERVAL)
        except BaseException:
            # 힘 읽기 실패 등에서도 로봇을 먼저 멈춥니다.
            self.stop_motion()
            raise
        raise RuntimeError(
            f'No contact within {distance:.0f} mm '
            f'(Fz change {change:.1f} N, needed -{force_drop:.1f} N).'
        )

    def move_tool_watching_force(self, increments, velocity, acceleration, force_limit) -> bool:
        """Tool-relative move that stops when the tool force (x, y, z) changes by force_limit (N).

        Returns True if it stopped on contact, False if the move finished.
        """
        # 툴 좌표계 상대 이동을 하면서 힘(x, y, z) 변화 크기가 force_limit 이상이면 멈춥니다.
        from DSR_ROBOT2 import DR_STATE_IDLE

        baseline = self.read_force_baseline()
        self.start_tool_relative_position(increments, velocity, acceleration)
        start_deadline = time.monotonic() + 1.0
        motion_started = False
        try:
            while True:
                force = self.get_tool_force()
                change = math.dist(force[:3], baseline)
                if change >= force_limit:
                    self.stop_motion()
                    self.wait_for_motion()
                    print(f'Contact: tool force changed {change:.1f} N '
                          f'(Fx/Fy/Fz {force[0]:.1f}, {force[1]:.1f}, {force[2]:.1f}).', flush=True)
                    return True
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    motion_started = True
                elif motion_started or time.monotonic() >= start_deadline:
                    return False
                time.sleep(FORCE_SAMPLE_INTERVAL)
        except BaseException:
            # 힘 읽기 실패 등에서도 로봇을 먼저 멈춥니다.
            self.stop_motion()
            raise

    def approach_until_contact(self, tcp_to_cap_mm: float) -> None:
        """Descend fast until the slow zone in front of the cap, then search for contact slowly."""
        # 캡까지 남은 거리가 CAP_SLOW_ZONE_MM 가 될 때까지 빠르게 내려간 뒤, 거기서부터 천천히 접촉을 찾습니다.
        fast_distance = tcp_to_cap_mm - CAP_SLOW_ZONE_MM
        if fast_distance > 0.0:
            print(f'Fast approach: +z {fast_distance:.0f} mm at {CAP_FAST_APPROACH_VELOCITY:g} mm/s.', flush=True)
            self.move_tool_relative_position(
                [0.0, 0.0, fast_distance, 0.0, 0.0, 0.0],
                CAP_FAST_APPROACH_VELOCITY,
                CAP_FAST_APPROACH_ACCELERATION,
            )
            print('Fast approach done.', flush=True)
        else:
            print(f'No fast approach (distance {tcp_to_cap_mm:g} <= slow zone {CAP_SLOW_ZONE_MM:g} mm).', flush=True)
        print(f'Slow contact search: up to {CAP_CONTACT_SEARCH_DISTANCE:g} mm at '
              f'{CAP_CONTACT_SEARCH_VELOCITY:g} mm/s.', flush=True)
        self.move_tool_z_until_contact(
            CAP_CONTACT_SEARCH_DISTANCE,
            CAP_CONTACT_SEARCH_VELOCITY,
            CAP_CONTACT_SEARCH_ACCELERATION,
            CAP_CONTACT_FORCE_N,
        )

    def measure_cap_target(self):
        """Return (x_mm, y_mm, z_mm, rz_deg): handle top in the TCP frame and the TCP z rotation across it."""
        # 손목 카메라 + 깊이로 손잡이 윗면 3D 점을 재서 TCP 좌표 (x, y, z mm)와 손가락이 수직이 되는 rz(도)를 구합니다.
        from robo_shot_bridge import cap_vision as cv

        measured = self.cap_vision.measure_handle_3d()
        cx, cy, bar_image_deg, depth_mm = measured[:4]
        bar_axis_camera = measured[4] if len(measured) > 4 else None
        base_to_tcp = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())
        base_to_flange = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        flange_to_camera = self.cap_vision.flange_to_camera_pose()
        rotation = cv.camera_to_tcp_rotation(flange_to_camera[:3, :3], base_to_tcp, base_to_flange)
        x_mm, y_mm, z_mm = cv.handle_point_in_tcp(
            cx, cy, self.cap_vision.intrinsics(), depth_mm,
            flange_to_camera, base_to_tcp, base_to_flange,
        )
        x_mm += CAP_GRIP_TRIM_MM[0] - self.cap_camera_bias_mm[0]
        y_mm += CAP_GRIP_TRIM_MM[1] - self.cap_camera_bias_mm[1]
        if bar_axis_camera is not None:
            # 깊이로 구한 3D 바 방향을 TCP 로 옮겨 XY 평면에 눕힌 각도 (캡 면이 기울어도 맞다)
            d_tcp = rotation @ bar_axis_camera
            bar_tcp_deg = math.degrees(math.atan2(d_tcp[1], d_tcp[0]))
        else:
            bar_tcp_deg = cv.image_axis_to_tcp_deg(bar_image_deg, rotation)
        rz = cv.gripper_rz_deg(bar_tcp_deg, GRIPPER_FINGER_AXIS_DEG)
        self.cap_vision.set_status(
            f'tcp->handle {x_mm:+.1f},{y_mm:+.1f},{z_mm:.0f} mm / bar {bar_tcp_deg:.1f} rz {rz:+.1f} deg'
        )
        return x_mm, y_mm, z_mm, rz

    def measure_cap_box_target(self):
        """Return (x_mm, y_mm, z_mm): the cap box center in the TCP frame (no handle angle)."""
        # 손목 카메라 + 깊이로 캡 박스(fuel_cap_attached) 중심 3D 점을 재서 TCP 좌표 (x, y, z mm)로 바꿉니다.
        # 손잡이가 가려져 손잡이 모델이 못 찾을 때 위치만이라도 맞추려고 쓴다.
        from robo_shot_bridge import cap_vision as cv

        cx, cy, depth_mm = self.cap_vision.measure_cap_box_3d()
        base_to_tcp = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())
        base_to_flange = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        x_mm, y_mm, z_mm = cv.handle_point_in_tcp(
            cx, cy, self.cap_vision.intrinsics(), depth_mm,
            self.cap_vision.flange_to_camera_pose(), base_to_tcp, base_to_flange,
        )
        x_mm += CAP_GRIP_TRIM_MM[0] - self.cap_camera_bias_mm[0]
        y_mm += CAP_GRIP_TRIM_MM[1] - self.cap_camera_bias_mm[1]
        self.cap_vision.set_status(f'tcp->cap box {x_mm:+.1f},{y_mm:+.1f},{z_mm:.0f} mm')
        return x_mm, y_mm, z_mm

    def center_on_cap_box(self) -> bool:
        """Move sideways until the TCP axis is over the cap box center; return False if no cap box is seen."""
        # 캡 박스를 먼저 보고 TCP 축을 캡 중심 위로 옮깁니다 (전진·회전 없음). 손잡이가 가려진 각도에서 벗어나게 한다.
        from robo_shot_bridge.cap_vision import CapVisionError

        for attempt in range(CAP_BOX_CENTER_MAX_STEPS):
            try:
                x_mm, y_mm, z_mm = self.measure_cap_box_target()
            except CapVisionError as error:
                print(f'Cap box not visible ({error}).', flush=True)
                return attempt > 0
            print(f'Cap box {attempt}: center at ({x_mm:+.1f}, {y_mm:+.1f}, {z_mm:.0f}) mm', flush=True)
            if math.hypot(x_mm, y_mm) <= CAP_FLIP_CENTER_TOLERANCE_MM:
                return True
            if self.move_tool_watching_force(
                [x_mm, y_mm, 0.0, 0.0, 0.0, 0.0], CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION,
                CAP_OPEN_CONTACT_FORCE_N,
            ):
                raise RuntimeError('Unexpected contact while centering on the cap box.')
            self._wait(CAP_SERVO_SETTLE_TIME)
        return True

    def flip_wrist_180(self) -> None:
        """Turn the tool 180 deg about its z axis with J6 only (the TCP lies on the J6 axis)."""
        # TCP 가 J6 축 위에 있어 툴 z축 180° 회전 = J6 만 180° 회전. 손목 특이점 근처에서도 안전하게 관절 이동으로 돈다.
        joints = self.get_current_joint_positions()
        joints[5] += -180.0 if joints[5] > 0.0 else 180.0  # 0° 쪽으로 돌려 관절 한계에서 멀어지게
        self.move_joints(joints, CAP_FLIP_JOINT_VELOCITY, CAP_FLIP_JOINT_ACCELERATION)
        self._wait(CAP_SERVO_SETTLE_TIME)

    def rotate_tool_z_with_joint6(self, angle_deg: float) -> None:
        """Rotate the tool about its z axis by angle_deg using J6 only (the TCP lies on the J6 axis)."""
        # TCP 가 J6 축 위에 있어 툴 z축 회전 = J6 회전. 손목 특이점 근처에서도 관절 이동으로 안전하게 돈다.
        from robo_shot_bridge import cap_vision as cv

        before = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())[:3, :3]
        joints = self.get_current_joint_positions()
        target = joints[5] + angle_deg
        if target > CAP_JOINT6_LIMIT_DEG:
            target -= 360.0
        elif target < -CAP_JOINT6_LIMIT_DEG:
            target += 360.0
        joints[5] = target
        self.move_joints(joints, CAP_FLIP_JOINT_VELOCITY, CAP_FLIP_JOINT_ACCELERATION)
        self._wait(CAP_SERVO_SETTLE_TIME)
        # J6 방향이 툴 z 와 같은지 확인 (다르면 손가락 각도가 틀어진다)
        a = math.radians(angle_deg)
        expected = before @ np.array([[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]])
        actual = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())[:3, :3]
        error = math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(expected.T @ actual) - 1.0) / 2.0))))
        if error > 3.0:
            raise RuntimeError(f'J6 rotation did not match the tool z rotation ({error:.1f} deg off).')

    def camera_side_score(self, rz_deg: float) -> float:
        """How well the camera faces CAP_CAMERA_SIDE_BASE after turning the tool by rz_deg (-1..1)."""
        from robo_shot_bridge import cap_vision as cv

        offset = self.cap_vision.flange_to_camera_pose()[:3, 3].copy()
        offset[2] = 0.0  # TCP 축에서 카메라까지 옆 방향 (툴 = 플랜지 방향)
        if np.linalg.norm(offset) < 1e-6:
            return 0.0
        a = math.radians(rz_deg)
        turn = np.array([[math.cos(a), -math.sin(a), 0.0], [math.sin(a), math.cos(a), 0.0], [0.0, 0.0, 1.0]])
        rotation = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())[:3, :3] @ turn
        direction = rotation @ offset
        return float(direction @ np.asarray(CAP_CAMERA_SIDE_BASE) / np.linalg.norm(direction))

    def choose_view_side(self) -> None:
        """Center on the handle, then turn the fingers across it with the camera on the B side."""
        # 1) 시작 자세에서 손잡이를 재고, TCP 축에서 떨어져 있으면 옆으로 옮겨 축 위에 둔다 (돌아도 화면에 남게)
        # 2) 손가락이 손잡이에 수직이 되는 두 회전(rz, rz±180°) 중 카메라가 B쪽(CAP_CAMERA_SIDE_BASE)에 오는 쪽으로 J6 회전
        # 3) 거기서 안 보이면 180° 반대쪽으로 돌아간다. 시작 자세에서 처음부터 안 보이면 180° 돌려 본다
        from robo_shot_bridge.cap_vision import CapVisionError

        self.cap_handle_aligned = False
        try:
            x_mm, y_mm, z_mm, rz = self.measure_cap_target()
        except CapVisionError as error:
            print(f'Cap not visible on the start side ({error}); trying the other side.', flush=True)
            self.flip_wrist_180()
            return
        if math.hypot(x_mm, y_mm) > CAP_FLIP_CENTER_TOLERANCE_MM:
            print(f'Centering on the handle before turning: move x {x_mm:+.1f} y {y_mm:+.1f} mm', flush=True)
            if self.move_tool_watching_force(
                [x_mm, y_mm, 0.0, 0.0, 0.0, 0.0], CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION,
                CAP_OPEN_CONTACT_FORCE_N,
            ):
                raise RuntimeError('Unexpected contact while centering on the cap handle.')
            self._wait(CAP_SERVO_SETTLE_TIME)
        other = rz - math.copysign(180.0, rz) if rz != 0.0 else 180.0
        turn = max((rz, other), key=self.camera_side_score)
        print(f'Turning {turn:+.1f} deg so the fingers cross the handle with the camera on the B side '
              f'(score {self.camera_side_score(turn):+.2f} vs {self.camera_side_score(rz if turn == other else other):+.2f}).',
              flush=True)
        self.rotate_tool_z_with_joint6(turn)
        self.cap_handle_aligned = True  # 손가락이 손잡이에 수직 (180° 뒤집어도 같은 각도)
        try:
            self.measure_cap_target()
        except CapVisionError as error:
            if CAP_BOX_FIRST and self.center_on_cap_box():
                # 손잡이는 가려졌어도 캡 박스가 보이면 B쪽에 머문다 (접근하며 캡 박스로 맞추다 손잡이를 다시 찾는다)
                print(f'Handle not visible on this side ({error}), but the cap box is; staying on this side.',
                      flush=True)
                return
            print(f'Cap not visible on this side ({error}); turning 180 deg to the other side.', flush=True)
            self.flip_wrist_180()

    def calibrate_camera_bias(self) -> None:
        """Measure the handle, flip the wrist 180 deg, measure again; their mean is the camera bias."""
        # 한쪽에서 재고 손목을 180° 돌려 반대편에서 다시 잽니다. 두 측정(TCP x, y)의 평균이 카메라 편향입니다.
        # 끝나면 반대편(돌린 쪽)에 머뭅니다.
        self.cap_camera_bias_mm = (0.0, 0.0)
        first = self.measure_cap_target()
        self.flip_wrist_180()
        second = self.measure_cap_target()
        bias = ((first[0] + second[0]) / 2.0, (first[1] + second[1]) / 2.0)
        print(f'Camera bias: side A ({first[0]:+.1f}, {first[1]:+.1f}), side B ({second[0]:+.1f}, {second[1]:+.1f}) '
              f'-> bias ({bias[0]:+.1f}, {bias[1]:+.1f}) mm', flush=True)
        if math.hypot(*bias) > CAP_MAX_CAMERA_BIAS_MM:
            raise RuntimeError(
                f'Camera bias {math.hypot(*bias):.0f} mm is too large; something moved between the two views.'
            )
        self.cap_camera_bias_mm = bias

    def approach_cap_with_camera(self):
        """Approach the handle, stopping to re-measure; return (remaining mm to handle top, contacted)."""
        # 지금 기울기를 유지한 채 멈춰서 재고 → 옆 보정 + rz + 조금 전진을 반복합니다. 이동마다 힘을 봅니다.
        # 손잡이 윗면까지 CAP_SERVO_STOP_MM 에 오면 제자리에서 다시 재 보정하고 남은 거리를 돌려줍니다.
        from robo_shot_bridge.cap_vision import CapVisionError

        remaining = None
        final_checks = 0
        previous_rz = None
        growing = 0
        last_rz_command = 0.0
        flipped = False
        handle_seen = self.cap_handle_aligned  # choose_view_side 에서 이미 손잡이 각도로 돌렸으면 True
        for step in range(CAP_SERVO_MAX_STEPS):
            try:
                x_mm, y_mm, z_mm, rz = self.measure_cap_target()
                handle_seen = True
            except CapVisionError as error:
                box = None
                if CAP_BOX_FIRST:
                    try:
                        box = self.measure_cap_box_target()
                    except CapVisionError:
                        box = None
                if box is not None:
                    # 손잡이는 가려졌지만 캡 박스는 보인다 → 캡 박스 중심으로 옆 보정 + 전진 (회전 없음) 후 다시 잰다
                    bx, by, bz = box
                    advance = max(0.0, min(CAP_SERVO_STEP_MM, bz - CAP_SERVO_STOP_MM))
                    print(f'Servo {step}: handle not found ({error}); cap box at ({bx:+.1f}, {by:+.1f}, {bz:.0f}) mm '
                          f'-> move x {bx:+.1f} y {by:+.1f} z +{advance:.0f}', flush=True)
                    if advance <= 0.0 and math.hypot(bx, by) <= CAP_SERVO_TOLERANCE_MM:
                        if not handle_seen:
                            raise RuntimeError(
                                'Reached the cap using only the cap box; the handle angle was never measured, '
                                'so the fingers cannot be aligned. Not gripping.'
                            ) from error
                        print('Servo: at the stop distance on the cap box; using the last handle angle.', flush=True)
                        return bz, False
                    if self.move_tool_watching_force(
                        [bx, by, advance, 0.0, 0.0, 0.0],
                        CAP_SERVO_VELOCITY,
                        CAP_SERVO_ACCELERATION,
                        CAP_OPEN_CONTACT_FORCE_N,
                    ):
                        return bz - advance, True
                    self._wait(CAP_SERVO_SETTLE_TIME)
                    remaining = bz - advance
                    last_rz_command = 0.0
                    previous_rz = None
                    continue
                if remaining is None:
                    raise
                if abs(last_rz_command) >= CAP_SERVO_FLIP_MIN_DEG and not flipped:
                    # 돌린 뒤 놓쳤으면 같은 손가락 각도가 되는 반대쪽(180°)으로 돌려 카메라가 캡을 보게 한다.
                    flip = -math.copysign(180.0, last_rz_command)
                    print(f'Camera lost the handle after turning {last_rz_command:+.1f} deg ({error}); '
                          f'turning {flip:+.0f} deg so the camera faces the cap.', flush=True)
                    flipped = True
                    last_rz_command = 0.0
                    self.move_tool_relative_position(
                        [0.0, 0.0, 0.0, 0.0, 0.0, flip], CAP_ROTATE_VELOCITY, CAP_ROTATE_ACCELERATION,
                    )
                    self._wait(CAP_SERVO_SETTLE_TIME)
                    previous_rz = None
                    continue
                # 회전 때문이 아니면 가까워져 가린 것으로 보고 마지막 예측 거리로 이어 갑니다.
                print(f'Camera lost the handle ({error}); continuing with {remaining:.0f} mm left.', flush=True)
                return remaining, False
            # 돌릴수록 rz 오차가 커지면 회전 방향(CAP_SERVO_RZ_SIGN)이 틀린 것 → 더 돌지 않고 멈춘다.
            if previous_rz is not None and abs(rz) > previous_rz + 2.0 and abs(rz) >= CAP_SERVO_RZ_DEADBAND_DEG:
                growing += 1
                if growing >= 2:
                    raise RuntimeError(
                        f'Cap handle angle error keeps growing ({previous_rz:.1f} -> {abs(rz):.1f} deg); '
                        'the rotation direction looks wrong. Flip CAP_SERVO_RZ_SIGN.'
                    )
            else:
                growing = 0
            previous_rz = abs(rz)

            rz_command = CAP_SERVO_RZ_SIGN * rz
            if step > 0:
                rz_command *= CAP_SERVO_RZ_GAIN
            if abs(rz) < CAP_SERVO_RZ_DEADBAND_DEG:
                rz_command = 0.0
            if step > 0:  # 첫 회전은 한 번에 맞춘다 (방향은 실물 확인됨, 시작 자세에 따라 90° 가까이 필요)
                rz_command = max(-CAP_SERVO_RZ_MAX_STEP_DEG, min(CAP_SERVO_RZ_MAX_STEP_DEG, rz_command))
            advance = max(0.0, min(CAP_SERVO_STEP_MM, z_mm - CAP_SERVO_STOP_MM))
            at_stop = advance <= 0.0
            print(f'Servo {step}: handle top at ({x_mm:+.1f}, {y_mm:+.1f}, {z_mm:.0f}) mm, rz err {rz:+.1f} '
                  f'-> move x {x_mm:+.1f} y {y_mm:+.1f} z +{advance:.0f} rz {rz_command:+.1f}', flush=True)
            if at_stop and math.hypot(x_mm, y_mm) <= CAP_SERVO_TOLERANCE_MM and rz_command == 0.0:
                return z_mm, False  # 멈춤 거리에서 다시 재 봐도 맞음
            if at_stop:
                final_checks += 1
            if abs(x_mm) + abs(y_mm) + abs(rz_command) + advance > 0.5:
                last_rz_command = rz_command
                if self.move_tool_watching_force(
                    [x_mm, y_mm, advance, 0.0, 0.0, rz_command],
                    CAP_SERVO_VELOCITY,
                    CAP_SERVO_ACCELERATION,
                    CAP_OPEN_CONTACT_FORCE_N,
                ):
                    return z_mm - advance, True
                self._wait(CAP_SERVO_SETTLE_TIME)  # 멈춰서 가라앉은 뒤 다시 잰다
            remaining = z_mm - advance
            if at_stop and final_checks > CAP_SERVO_FINAL_CHECKS:
                print(f'Servo: still off after {CAP_SERVO_FINAL_CHECKS} re-checks; using last correction.', flush=True)
                return remaining, False
        return remaining, False

    def cap_open(self) -> None:
        """Locate and remove the fuel-door cap."""
        # 주유구 캡의 위치를 찾아 분리합니다.
        # 시작 조건: 손목 카메라에 캡이 보이고, TCP z축이 캡 쪽(+z = 캡 방향)을 향한 자세.
        # 0-) 캡 박스(fuel_cap_attached)를 먼저 찾아 TCP 축을 캡 중심 위로 옮긴다 (CAP_BOX_FIRST)
        #     손잡이가 가려져 손잡이 모델이 못 찾아도, 캡 박스가 보이면 그걸로 옆 보정 + 전진하며 손잡이를 다시 찾는다
        # 0) 손가락을 오므리고 손목(J6)을 180° 돌려 B쪽(반대편)에서 본다 (손-눈 보정: config/camera_hand_eye.yaml)
        #    CAP_VIEW_BOTH_SIDES 면 양쪽에서 재서 남은 카메라 편향도 구한다
        # 1) 지금 기울기를 유지한 채 멈춰서 카메라(+깊이)로 손잡이를 재고, 편향을 뺀 값으로 옆 보정 + rz + 15mm 전진을 반복
        #    (손잡이 윗면 40mm 앞에서 제자리 재측정 보정)
        # 2) 손잡이 중앙(윗면 + 6mm)이 TCP 에 오도록 천천히 들어감
        #    모든 이동에서 툴 힘 변화가 5N 이상이면 그 자리에서 멈춘다
        # 3) 순응 제어를 켜고 그리퍼 닫기 → TCP rz -90° 회전
        #    잡기 확인(RG2 grip detected + 폭)이 안 되면 그리퍼를 열고 돌리지 않고 멈춤
        # 4) 순응 제어를 끄고 -z 로 물러나기 → 캡을 아직 쥐고 있는지 다시 확인
        if self.cap_vision is None:
            raise NotImplementedError(
                'Cap handle vision is not connected (cap_vision is None).'
            )
        self.ensure_gripper_tcp()
        if poses.CAP_OPEN_START is not None:
            self.move_task_position(
                poses.CAP_OPEN_START,
                COVER_START_VELOCITY,
                COVER_START_ACCELERATION,
            )
        if CAP_VIEW_BOTH_SIDES or CAP_ALIGN_FROM_FLIPPED_SIDE:
            self.grip_close()  # 손가락을 오므려 손목을 돌릴 때 주변(주유구 문)을 쓸지 않게
        self.cap_handle_aligned = False
        if CAP_BOX_FIRST:
            # 캡 박스를 먼저 찾아 TCP 축을 캡 중심 위로 옮긴다 → 손목을 돌려도 캡이 화면에 남고 손잡이도 잘 보인다
            if not self.center_on_cap_box():
                print('Cap box not visible at the start; continuing with the handle model.', flush=True)
        if CAP_VIEW_BOTH_SIDES:
            self.calibrate_camera_bias()  # 양쪽을 재고 B쪽에 머뭄
        elif CAP_ALIGN_FROM_FLIPPED_SIDE:
            self.choose_view_side()  # 손잡이 축 위로 옮긴 뒤 B쪽으로. 안 보이면 보이는 쪽에 머뭄
        self.grip_open()
        remaining, contacted = self.approach_cap_with_camera()
        if not contacted:
            final = remaining + CAP_GRIP_MAX_PAST_TOP_MM
            print(f'Final approach: up to +z {final:.0f} mm (handle top + {CAP_GRIP_MAX_PAST_TOP_MM:g}) '
                  f'until the fingers touch the cap at {CAP_FINAL_APPROACH_VELOCITY:g} mm/s.', flush=True)
            contacted = self.move_tool_watching_force(
                [0.0, 0.0, final, 0.0, 0.0, 0.0],
                CAP_FINAL_APPROACH_VELOCITY,
                CAP_FINAL_APPROACH_ACCELERATION,
                CAP_OPEN_CONTACT_FORCE_N,
            )
        if contacted:
            print(f'Touched the cap; backing off {CAP_CONTACT_BACKOFF_MM:g} mm and gripping.', flush=True)
            self.move_tool_relative_position(
                [0.0, 0.0, -CAP_CONTACT_BACKOFF_MM, 0.0, 0.0, 0.0],
                CAP_FINAL_APPROACH_VELOCITY,
                CAP_FINAL_APPROACH_ACCELERATION,
            )
        else:
            print('No contact within the maximum depth; gripping there.', flush=True)

        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            self.grip_close()
            if CAP_GRIP_CHECK_ENABLED:
                # 잡지 못했으면 돌리지 않는다 (잘못된 힘 감지로 캡 앞에서 닫은 경우 등)
                gripped, state = self.check_grip()
                print(f'Grip check: {state.describe()}', flush=True)
                if not gripped:
                    self.grip_open()
                    raise RuntimeError(
                        f'Cap handle not gripped ({state.describe()}; need grip detected and '
                        f'width >= {CAP_GRIP_MIN_WIDTH_MM:g} mm). Opened the gripper; not unscrewing.'
                    )
            self.start_tool_relative_position(
                [0.0, 0.0, 0.0, 0.0, 0.0, CAP_UNSCREW_DEG],
                CAP_ROTATE_VELOCITY,
                CAP_ROTATE_ACCELERATION,
            )
            self.wait_for_motion()
        except BaseException:
            self.stop_motion()
            raise
        finally:
            self.release_compliance()

        self.move_tool_relative_position(
            [0.0, 0.0, -CAP_RETRACT_DISTANCE, 0.0, 0.0, 0.0],
            CAP_RETRACT_VELOCITY,
            CAP_RETRACT_ACCELERATION,
        )
        if CAP_GRIP_CHECK_ENABLED:
            gripped, state = self.check_grip()
            print(f'Grip check after removal: {state.describe()}', flush=True)
            if not gripped:
                raise RuntimeError(f'Cap was lost while removing it ({state.describe()}).')

    def cap_store(self) -> None:
        """Carry the removed fuel-door cap from the inlet to just above the cap holder."""
        # 분리한 주유구 캡을 들고 거치대(cap_holder) 바로 위까지 옮깁니다.
        # 시작 조건: cap_open 이 끝나 캡 손잡이를 쥐고 주유구에서 물러난 자세.
        # 1) COVER_START 로 직선 복귀 (방향은 J6 한계 안에서 돌 수 있는 만큼)
        # 2) +z 200mm 올라가 → 제자리에서 CAP_STORE_VIEW 방향으로 회전 → CAP_STORE_VIEW 로 내려온다
        # 3) CAP_STORE_HOLDER 기울기로 바꾸며 50mm 앞까지 → 툴 +z 로 곧게 들어가 CAP_STORE_HOLDER (힘 변화 감시)
        self.ensure_gripper_tcp()
        self.require_cap_gripped('before cap_store')
        self.return_to_cover_start()
        self.move_to_cap_store_view()
        self.enter_cap_holder()
        self.require_cap_gripped('above the cap holder')
        raise NotImplementedError(
            'The cap is just above the cap holder; hanging it on the holder is not implemented yet.'
        )

    def require_cap_gripped(self, when: str) -> None:
        """Raise unless the RG2 still reports the cap handle gripped."""
        if not CAP_GRIP_CHECK_ENABLED:
            return
        gripped, state = self.check_grip()
        print(f'Grip check ({when}): {state.describe()}', flush=True)
        if not gripped:
            raise RuntimeError(f'Cap is not gripped {when} ({state.describe()}).')

    def return_to_cover_start(self) -> None:
        """Move linearly to COVER_START, turning about the tool z only as far as the J6 limit allows."""
        # COVER_START 위치로 직선 이동합니다. 방향도 COVER_START 로 맞추되, J6 가 한계(±CAP_JOINT6_LIMIT_DEG)를
        # 넘게 되면 넘는 만큼은 툴 z축으로 덜 돌린다 (TCP 가 J6 축 위라 위치는 그대로).
        # 역기구학이 안 풀리면 지금 방향을 유지한 채 위치만 옮긴다.
        from DSR_ROBOT2 import get_current_solution_space
        from robo_shot_bridge import cap_vision as cv

        target = list(poses.COVER_START)
        current_j6 = self.get_current_joint_positions()[5]
        try:
            joints = self.inverse_kinematics(target, get_current_solution_space())
        except RuntimeError as error:
            current = self.get_current_cartesian_position()
            target = target[:3] + list(current[3:6])
            print(f'COVER_START orientation not reachable ({error}); keeping the current orientation.', flush=True)
        else:
            j6 = joints[5] + 360.0 * round((current_j6 - joints[5]) / 360.0)  # 지금 J6 에서 가장 가까운 같은 방향
            allowed = max(-CAP_JOINT6_LIMIT_DEG, min(CAP_JOINT6_LIMIT_DEG, j6))
            if allowed != j6:
                short = allowed - j6
                a = math.radians(short)
                turn = np.eye(4)
                turn[:2, :2] = [[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]
                target = cv.matrix_to_zyz_pose(cv.zyz_pose_to_matrix(target) @ turn)
                print(f'COVER_START needs J6 {j6:.1f} deg (limit {CAP_JOINT6_LIMIT_DEG:g}); '
                      f'stopping {short:+.1f} deg short about the tool z.', flush=True)
        print(f'Returning to COVER_START: {format_pose(target)}', flush=True)
        self.move_task_position(target, COVER_START_VELOCITY, COVER_START_ACCELERATION)

    def move_to_cap_store_view(self) -> None:
        """Lift, turn in place to the CAP_STORE_VIEW orientation, then come down to CAP_STORE_VIEW."""
        # 1) 지금 자세(COVER_START) 그대로 베이스 +z 로 CAP_STORE_LIFT_MM 직선 상승
        # 2) 그 위치에서 방향만 CAP_STORE_VIEW 의 방향으로 회전 (위치 고정)
        # 3) CAP_STORE_VIEW 로 직선 하강 → 손목 카메라가 거치대를 본다
        current = self.get_current_cartesian_position()
        lifted = [current[0], current[1], current[2] + CAP_STORE_LIFT_MM, *current[3:6]]
        print(f'Lifting +z {CAP_STORE_LIFT_MM:g} mm: {format_pose(lifted)}', flush=True)
        self.move_task_position(lifted, CAP_STORE_VIEW_VELOCITY, CAP_STORE_VIEW_ACCELERATION)
        turned = lifted[:3] + list(poses.CAP_STORE_VIEW[3:6])
        print(f'Turning in place to the cap holder view orientation: {format_pose(turned)}', flush=True)
        self.move_task_position(turned, CAP_STORE_VIEW_VELOCITY, CAP_STORE_VIEW_ACCELERATION)
        print(f'Coming down to the cap holder view: {format_pose(poses.CAP_STORE_VIEW)}', flush=True)
        self.move_task_position(list(poses.CAP_STORE_VIEW), CAP_STORE_VIEW_VELOCITY, CAP_STORE_VIEW_ACCELERATION)
        self._wait(CAP_SERVO_SETTLE_TIME)

    def enter_cap_holder(self) -> None:
        """Turn to the CAP_STORE_HOLDER tilt short of it, then go straight in along the tool z to CAP_STORE_HOLDER."""
        # 들어갈 자리 = CAP_STORE_HOLDER 에서 툴 -z 로 CAP_STORE_ENTER_MM 물러난 곳 (같은 기울기).
        # 거기까지는 위치와 방향을 함께 바꾸며 직선 이동, 거기서부터는 기울기를 유지한 채 툴 +z 로만 들어간다.
        from robo_shot_bridge import cap_vision as cv

        holder = cv.zyz_pose_to_matrix(poses.CAP_STORE_HOLDER)
        entry = holder.copy()
        entry[:3, 3] -= holder[:3, 2] * CAP_STORE_ENTER_MM
        entry_pose = cv.matrix_to_zyz_pose(entry)
        print(f'Turning to the cap holder tilt, {CAP_STORE_ENTER_MM:g} mm short: {format_pose(entry_pose)}', flush=True)
        self.move_task_position(entry_pose, CAP_STORE_VIEW_VELOCITY, CAP_STORE_VIEW_ACCELERATION)
        print(f'Going straight in +z {CAP_STORE_ENTER_MM:g} mm to {format_pose(poses.CAP_STORE_HOLDER)}', flush=True)
        if self.move_tool_watching_force(
            [0.0, 0.0, CAP_STORE_ENTER_MM, 0.0, 0.0, 0.0],
            CAP_STORE_ENTER_VELOCITY,
            CAP_STORE_ENTER_ACCELERATION,
            CAP_STORE_CONTACT_FORCE_N,
        ):
            raise RuntimeError('Unexpected contact while moving the cap in over the cap holder.')

    def pump_pick(self) -> None:
        """Locate and pick up the fuel pump."""
        # 연료 펌프의 위치를 찾은 뒤 들어 올립니다.
        # 그리퍼 TCP 로 다가가 잡고, 확실히 잡았을 때만 TCP 를 Pump 로 바꿉니다.
        self.ensure_gripper_tcp()
        self._pump_pick_motion()
        self.switch_to_pump_tcp_after_grip()

    def _pump_pick_motion(self) -> None:
        """Approach, grip and lift the pump with the gripper TCP (not implemented yet)."""
        # TODO: 펌프 위치로 이동 → grip_close → 들어 올리기. 끝나면 pump_pick 이 잡기를 확인하고 TCP 를 바꾼다.
        raise NotImplementedError(
            'Fuel-pump motion is not implemented; '
            'calibrated poses are required.'
        )

    def pump_fuel(self) -> None:
        """Approach the open fuel-filler opening and insert the picked pump."""
        # 집은 펌프를 열린 주유구로 접근해 넣습니다. TCP 는 Pump 여야 합니다 (pump_pick 이 잡기를 확인하고 바꿈).
        # 예전에는 여기서 COVER_START 로 movel 했지만 COVER_START 는 그리퍼 TCP 기준이라
        # Pump TCP 로 가면 플랜지가 다른 곳으로 가서 충돌할 수 있어 뺐다. Pump TCP 기준 시작 자세를 새로 잡아 넣을 것.
        self.require_pump_tcp()
        raise NotImplementedError(
            'Fuel-pump insertion motion is not implemented; '
            'calibrated poses are required.'
        )

    def pump_place(self) -> None:
        """Withdraw the pump after fueling and return it to its pump position."""
        # 연료 주입이 끝나면 펌프를 뒤로 빼고 주유기가 있던 위치로 돌려놓습니다.
        # Pump TCP 로 시작 → 펌프를 놓고 뒤로 뺀 뒤, 확실히 놓았을 때만 TCP 를 그리퍼로 바꿉니다.
        self.require_pump_tcp()
        self._pump_place_motion()
        self.switch_to_gripper_tcp_after_release()

    def _pump_place_motion(self) -> None:
        """Withdraw the pump, put it back, open the gripper and back away (not implemented yet)."""
        # TODO: 주유구에서 빼기 → 주유기 위치에 걸기 → grip_open → 뒤로 빼기. 끝나면 pump_place 가 놓기를 확인하고 TCP 를 바꾼다.
        raise NotImplementedError(
            'Fuel-pump withdrawal and placement motion is not implemented; '
            'calibrated poses are required.'
        )

    def cap_pick(self) -> None:
        """Locate and pick up the stored fuel-door cap after fueling."""
        # 주유를 완료한 뒤 보관된 주유구 캡의 위치를 찾아 집습니다.
        self.ensure_gripper_tcp()
        self.grip_open()
        self.grip_close()
        raise NotImplementedError(
            'Fuel-door cap pickup motion is not implemented; '
            'calibrated poses are required.'
        )

    def cap_close(self) -> None:
        """Put the held cap back on the fuel-filler opening and screw it in."""
        # 손에 든 캡을 주유구에 다시 끼워 돌려 잠급니다 (cap_open 의 반대 순서).
        # 시작 조건: 그리퍼가 캡 손잡이를 잡고 있고, TCP z축이 주유구 쪽(+z)을 향하며 TCP 축이 주유구 중심 위에 있고,
        #           손잡이 방향이 cap_open 으로 푼 뒤(rz -90°) 방향과 같은 자세.
        # 1) +z 로 천천히 내려가다 접촉(툴 Fz 반력)이 감지되면 정지
        # 2) 순응 제어를 켜고 TCP rz +90° 로 돌려 잠금 (cap_open 의 반대 방향)
        # 3) 그리퍼를 열어 놓고 순응 제어를 끈 뒤 -z 로 물러나기
        self.ensure_gripper_tcp()
        if poses.CAP_CLOSE_START is not None:
            self.move_task_position(
                poses.CAP_CLOSE_START,
                COVER_START_VELOCITY,
                COVER_START_ACCELERATION,
            )

        self.approach_until_contact(CAP_CLOSE_TCP_TO_CAP_MM)

        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            self.start_tool_relative_position(
                [0.0, 0.0, 0.0, 0.0, 0.0, -CAP_UNSCREW_DEG],
                CAP_ROTATE_VELOCITY,
                CAP_ROTATE_ACCELERATION,
            )
            self.wait_for_motion()
            # 끝까지 돌려 잠근 뒤에만 캡을 놓는다 (도중 오류면 캡을 쥔 채 멈춘다).
            self.grip_open()
        except BaseException:
            self.stop_motion()
            raise
        finally:
            self.release_compliance()

        self.move_tool_relative_position(
            [0.0, 0.0, -CAP_RETRACT_DISTANCE, 0.0, 0.0, 0.0],
            CAP_RETRACT_VELOCITY,
            CAP_RETRACT_ACCELERATION,
        )

    def cover_close(self) -> None:
        """Close the fuel-door cover."""
        # 주유구 커버를 닫습니다.
        self.ensure_gripper_tcp()
        raise NotImplementedError(
            'Fuel-door cover closing motion is not implemented; '
            'calibrated poses are required.'
        )


@contextmanager
def robot_session(robot_id, robot_model):
    """Initialize ROS and the Doosan API, then release them on exit."""
    # ROS와 두산 API를 초기화하고 종료 시 해제합니다.
    import rclpy
    import DR_init

    rclpy.init()
    node = None
    try:
        node = rclpy.create_node('doosan_m0609_control', namespace=robot_id)
        DR_init.__dsr__id = robot_id
        DR_init.__dsr__model = robot_model
        DR_init.__dsr__node = node

        from DSR_ROBOT2 import (
            DR_BASE,
            DR_TOOL,
            OFF,
            ON,
            get_current_posj,
            get_current_posx,
            movej,
            movel,
            movec,
            amovel,
            amovec,
            check_motion,
            mwait,
            set_digital_output,
            set_robot_mode,
            wait,
            ROBOT_MODE_MANUAL,
            ROBOT_MODE_AUTONOMOUS,
            DR_MV_MOD_REL,
            get_robot_mode,
        )

        yield DoosanMotion(
            get_current_posj,
            get_current_posx,
            movej,
            movel,
            movec,
            amovel,
            amovec,
            check_motion,
            mwait,
            set_digital_output,
            wait,
            ON,
            OFF,
            DR_BASE,
            DR_TOOL,
            set_robot_mode,
            ROBOT_MODE_MANUAL,
            ROBOT_MODE_AUTONOMOUS,
            DR_MV_MOD_REL,
            get_robot_mode,
            node,
        )
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
