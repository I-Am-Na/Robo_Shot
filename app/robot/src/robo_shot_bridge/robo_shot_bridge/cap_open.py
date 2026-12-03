"""cap_open 을 11단계로 나눠 키 하나씩 실행한다 (주유구 캡 찾아서 잡고 돌려 빼기).

실행: ros2 run robo_shot_bridge cap_open_steps [--record]
      (robot_control 메뉴와 동시에 쓰지 않는다. 같은 로봇에 명령이 섞인다.)
창(cap_open steps) 왼쪽 = 손목 카메라 YOLO 검출 화면, 오른쪽 = 단계 목록·상태.
키 (창을 누른 상태에서): s 다음 동작 / b 이전 동작(로봇은 안 움직이고 단계만 되돌림) / p 멈춤(ESC·스페이스도) / q 끝

robot_motion.py 의 DoosanMotion.cap_open 과 보조 메서드·조정 값을 복사해 만들었다 (2026-12-03).
robot_motion.py 는 바꾸지 않았다. 이 파일의 값과 코드는 robot_motion.py 와 따로 고친다.
CapOpenMotion 은 DoosanMotion 을 상속해 그리퍼·TCP·측정 같은 기본 동작은 robot_motion.py 것을 쓰고,
cap_open 단계와 (p 로 멈출 수 있는) 이동 메서드만 이 파일의 것으로 바꾼다.
"""

import math
import time

import numpy as np

from robo_shot_bridge import poses
from robo_shot_bridge.robot_motion import DoosanMotion, format_pose

# --- 조정 값 (robot_motion.py 에서 복사) ---
COVER_START_VELOCITY = 70.0  # COVER_START로 이동할 때의 속도
COVER_START_ACCELERATION = 70.0  # COVER_START로 이동할 때의 가속도
# --- cap_open (캡 손잡이 잡고 돌려 빼기) ---
# TCP XY 평면에서 그리퍼 손가락이 닫히는 방향(도, TCP +X 기준). 실제 그리퍼에서 재서 맞출 것.
GRIPPER_FINGER_AXIS_DEG = 0.0
CAP_ROTATE_VELOCITY = 30.0  # TCP z축 회전 속도(도/s)
CAP_ROTATE_ACCELERATION = 30.0
CAP_UNSCREW_DEG = -90.0  # 잡은 뒤 TCP z축으로 돌려 푸는 각도(도). +90 으로 시험해 본 뒤 사용자 요청으로 -90 으로 되돌림
CAP_OPEN_USE_FORCE = False  # False 면 cap_open 의 모든 이동에서 힘을 읽지 않는다 (2026-12-03 사용자 요청: 특이점 근처라 힘이 0 으로 와 멈춤)
CAP_OPEN_CONTACT_FORCE_N = 5.0  # (cap_open) 다가가는 모든 이동에서 툴 힘(x,y,z) 변화가 이 이상이면 멈추고 잡는다(N)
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
# cap_open 시작 자세 = COVER_START 를 툴 y 축으로 이만큼 돌린 자세 (TCP 점은 그대로). 손목 특이점(J5 ≈ 0, 툴 힘 0)을 피한다.
CAP_OPEN_TILT_DEG = 15.0
CAP_OPEN_MIN_J5_DEG = 10.0  # 기울인 시작 자세의 |J5| 가 이보다 작으면 움직이지 않는다
CAP_OPEN_MAX_J3_DEG = 133.0  # 기울인 시작 자세의 |J3| 가 이보다 크면 움직이지 않는다 (한계 ±135°)
# True 면 cover_open 이 끝난 자리(누르는 곳 앞 COVER_MID_MM)에서 시작 자세로 옮기지 않고 바로 cap_open 을 한다 (2026-12-03 사용자 요청).
# cover_open 이 끝난 관절값에서 CAP_OPEN_FROM_COVER_END_TOL_DEG 이상 움직였으면 예전처럼 시작 자세로 간다.
CAP_OPEN_FROM_COVER_END = True
CAP_OPEN_FROM_COVER_END_TOL_DEG = 1.0
CAP_COMPLIANCE_SETTLE_TIME = 0.5  # 순응 제어를 켠 뒤 안정되길 기다리는 시간(s)
# 잡기 확인 (RG2 Modbus 피드백, rg2_feedback.py). 그리퍼를 닫은 뒤 손가락이 손잡이에 막혀 멈췄는지 본다.
# 빈 채로 닫으면 폭 약 0.7mm (2026-12-02 실측). 손잡이를 잡으면 손잡이 두께만큼 벌어진 채로 멈추고 grip detected 가 켜진다.
CAP_GRIP_CHECK_ENABLED = True  # False 면 잡기 확인을 건너뛴다 (예전 동작)
CAP_GRIP_MIN_WIDTH_MM = 3.0  # 닫은 뒤 폭이 이보다 작으면 빈손으로 본다. compare_gripper_width.py 로 잰 손잡이 폭보다 작게
CAP_GRIP_BUSY_TIMEOUT = 2.0  # 손가락이 멈출 때까지(busy 꺼짐) 기다리는 최대 시간(s)
COVER_SETTLE_TIME = 0.5  # 멈춘 뒤 영상을 보기 전에 기다리는 시간(s)
# cap_open 시작 자세(COVER_START 기울임)로 관절 이동할 때 속도
CAP_RETURN_JOINT_VELOCITY = 30.0  # COVER_START 로 관절 이동할 때 속도(도/s). 캡을 쥐고 있어 느리게
CAP_RETURN_JOINT_ACCELERATION = 30.0
FORCE_SAMPLE_INTERVAL = 0.05  # 힘 읽기 간격(s)


class StepPaused(Exception):
    """p (또는 ESC·스페이스)로 단계를 멈췄다. 로봇은 정지했고, 같은 단계를 s 로 다시 할 수 있다."""


class CapOpenMotion(DoosanMotion):
    """DoosanMotion with the cap_open step split into numbered steps (s: next, b: back, p: stop)."""

    # --- 멈춤(p) 처리 ---
    # 두산 API 는 한 스레드에서만 부른다 (같은 노드를 두 스레드가 돌리면 꼬인다).
    # 그래서 모든 이동을 비동기로 시작하고, 끝날 때까지 기다리는 동안 pause_event 를 본다.
    # p 를 누르면 화면 스레드는 pause_event 만 켜고, 정지(stop_motion)는 이동을 보낸 이 스레드가 한다.
    pause_event = None  # threading.Event. 단계 실행기가 넣는다 (없으면 멈춤 검사 없음)

    def check_pause(self) -> None:
        """Raise StepPaused if p was pressed (the robot is idle at this point)."""
        if self.pause_event is not None and self.pause_event.is_set():
            raise StepPaused('멈춤 (p)')

    def _watch_motion(self) -> None:
        """Wait until the motion just started is done; on p, stop the robot and raise StepPaused."""
        from DSR_ROBOT2 import DR_STATE_IDLE

        start_deadline = time.monotonic() + 2.0
        started = False
        while True:
            if self.pause_event is not None and self.pause_event.is_set():
                self.stop_motion()
                for _ in range(100):  # 멈출 때까지 최대 5초
                    status = self._check_motion()
                    if status < 0 or status == DR_STATE_IDLE:
                        break
                    time.sleep(0.05)
                raise StepPaused('멈춤 (p): 로봇을 세웠습니다')
            status = self._check_motion()
            if status < 0:
                raise RuntimeError('Could not read the robot motion state.')
            if status != DR_STATE_IDLE:
                started = True
            elif started or time.monotonic() >= start_deadline:
                if not started:
                    print('Note: the motion never showed as running (too short, or rejected: check the pendant alarm).',
                          flush=True)
                return
            time.sleep(0.05)

    def move_joints(self, joints, velocity, acceleration):
        """Joint move that p can stop."""
        self.check_pause()
        self.start_joint_position(joints, velocity, acceleration)
        self._watch_motion()

    def move_task_position(self, position, velocity, acceleration):
        """Base-frame linear move that p can stop."""
        self.check_pause()
        self.start_task_position(position, velocity, acceleration)
        self._watch_motion()

    def move_tool_relative_position(self, increments, velocity, acceleration):
        """Tool-relative linear move that p can stop."""
        self.check_pause()
        self.start_tool_relative_position(increments, velocity, acceleration)
        self._watch_motion()

    def wait_for_motion(self, on_poll=None):
        """Wait for an async motion (e.g. the unscrew turn); p stops it."""
        self._watch_motion()
        return True

    # --- 단계 상태 ---

    def reset_cap_open_state(self, first_step: int = 1) -> None:
        """Forget what the steps from first_step on have measured (used on start and on b)."""
        if first_step <= 3:
            self.box_center_attempt = 0
        if first_step <= 4:
            self.view_rz = None  # 4단계에서 잰 손잡이 rz (5단계에서 돌릴 각도)
            self.view_flipped_blind = False  # 4단계에서 손잡이를 못 봐 180° 돌렸다 (5단계 건너뜀)
            self.cap_handle_aligned = False
        if first_step <= 7:
            self.servo = None  # 7단계 접근 상태 (처음 7단계를 할 때 만든다)
            self.approach_result = None  # 7단계 결과 (남은 거리 mm, 접촉 여부)
        if first_step <= 8:
            self.final_approach_done = False  # 8단계를 이미 했다 (b 로 돌아와 다시 해도 더 들어가지 않게)
        if first_step <= 1:
            self.cap_camera_bias_mm = (0.0, 0.0)

    # --- 1~11 단계 (cap_open 순서) ---
    # 각 단계는 True(끝남 → 다음 단계로) / False(같은 단계를 s 로 한 번 더) 를 돌려준다.

    def cap_step_start_pose(self) -> bool:
        """1. TCP check and start pose."""
        if self.cap_vision is None:
            raise NotImplementedError('Cap handle vision is not connected (cap_vision is None).')
        self.reset_cap_open_state(1)
        self.clear_markers()
        self.ensure_gripper_tcp()
        if self.starts_at_cover_open_end():
            pass  # cover_open 이 끝난 자리에서 바로 시작 (시작 자세로 옮기지 않음)
        elif poses.CAP_OPEN_START is not None:
            self.move_task_position(poses.CAP_OPEN_START, COVER_START_VELOCITY, COVER_START_ACCELERATION)
        else:
            self.move_to_tilted_cap_start()
        return True

    def cap_step_close_fingers(self) -> bool:
        """2. Close the fingers so the wrist turn does not sweep the fuel door."""
        if CAP_VIEW_BOTH_SIDES or CAP_ALIGN_FROM_FLIPPED_SIDE:
            self.grip_close()
        else:
            print('Skipped: the wrist does not turn (CAP_ALIGN_FROM_FLIPPED_SIDE and CAP_VIEW_BOTH_SIDES are off).')
        return True

    def cap_step_center_on_box(self) -> bool:
        """3. One sideways move toward the cap box center (repeat until centered, at most CAP_BOX_CENTER_MAX_STEPS)."""
        from robo_shot_bridge.cap_vision import CapVisionError

        if not CAP_BOX_FIRST:
            print('Skipped: CAP_BOX_FIRST is off.')
            return True
        attempt = self.box_center_attempt
        try:
            x_mm, y_mm, z_mm = self.measure_cap_box_target()
        except CapVisionError as error:
            print(f'Cap box not visible ({error}).', flush=True)
            if attempt == 0:
                print('Cap box not visible at the start; continuing with the handle model.', flush=True)
            return True
        print(f'Cap box {attempt}: center at ({x_mm:+.1f}, {y_mm:+.1f}, {z_mm:.0f}) mm', flush=True)
        if math.hypot(x_mm, y_mm) <= CAP_FLIP_CENTER_TOLERANCE_MM:
            print('Centered on the cap box.', flush=True)
            return True
        if self.cap_open_move([x_mm, y_mm, 0.0, 0.0, 0.0, 0.0], CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION):
            raise RuntimeError('Unexpected contact while centering on the cap box.')
        self._wait(CAP_SERVO_SETTLE_TIME)
        self.box_center_attempt = attempt + 1
        if self.box_center_attempt >= CAP_BOX_CENTER_MAX_STEPS:
            print(f'Moved {CAP_BOX_CENTER_MAX_STEPS} times; going on.', flush=True)
            return True
        return False  # s 로 다시 재서 확인

    def cap_step_view_measure(self) -> bool:
        """4. Measure the handle; move it onto the TCP axis (or turn 180 deg if it is not seen)."""
        from robo_shot_bridge.cap_vision import CapVisionError

        self.cap_handle_aligned = False
        self.view_rz = None
        self.view_flipped_blind = False
        if CAP_VIEW_BOTH_SIDES:
            self.calibrate_camera_bias()  # 양쪽을 재고 B쪽에 머문다 (5단계 없음)
            self.view_flipped_blind = True
            return True
        if not CAP_ALIGN_FROM_FLIPPED_SIDE:
            print('Skipped: CAP_ALIGN_FROM_FLIPPED_SIDE is off.')
            self.view_flipped_blind = True
            return True
        try:
            x_mm, y_mm, z_mm, rz = self.measure_cap_target()
        except CapVisionError as error:
            print(f'Cap not visible on the start side ({error}); trying the other side.', flush=True)
            print('WARNING: the handle angle is not known yet; the fingers are aligned only if step 7 sees the handle.',
                  flush=True)
            self.flip_wrist_180()
            self.view_flipped_blind = True
            return True
        self.view_rz = rz
        if math.hypot(x_mm, y_mm) > CAP_FLIP_CENTER_TOLERANCE_MM:
            print(f'Centering on the handle before turning: move x {x_mm:+.1f} y {y_mm:+.1f} mm', flush=True)
            if self.cap_open_move([x_mm, y_mm, 0.0, 0.0, 0.0, 0.0], CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION):
                raise RuntimeError('Unexpected contact while centering on the cap handle.')
            self._wait(CAP_SERVO_SETTLE_TIME)
        else:
            print(f'Handle on the TCP axis ({x_mm:+.1f}, {y_mm:+.1f}) mm; no sideways move.', flush=True)
        return True

    def cap_step_view_turn(self) -> bool:
        """5. Turn J6 so the fingers cross the handle with the camera on the B side, then look again."""
        from robo_shot_bridge.cap_vision import CapVisionError

        if self.view_flipped_blind or self.view_rz is None:
            print('Skipped: no handle angle from step 4.')
            return True
        rz = self.view_rz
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
                print(f'Handle not visible on this side ({error}), but the cap box is; staying on this side.',
                      flush=True)
                return True
            print(f'Cap not visible on this side ({error}); turning 180 deg to the other side.', flush=True)
            self.flip_wrist_180()
        return True

    def cap_step_open_fingers(self) -> bool:
        """6. Open the fingers before going in."""
        self.grip_open()
        return True

    def cap_step_approach_once(self) -> bool:
        """7. One stop-measure-move toward the handle (repeat until 40 mm in front of the handle top)."""
        if self.servo is None:
            self.servo = self.new_servo_state()
        result = self.servo_once(self.servo)
        if result is None:
            return False  # s 로 다음 접근
        self.approach_result = result
        print(f'Approach done: {result[0]:.0f} mm left to the handle top, contact {result[1]}.', flush=True)
        return True

    def cap_step_final_approach(self) -> bool:
        """8. Go in the remaining distance + CAP_GRIP_MAX_PAST_TOP_MM (back off if it touched)."""
        if self.final_approach_done:
            print('Already went in (step 8 done); not moving again.', flush=True)
            return True
        if self.approach_result is None:
            raise RuntimeError('Step 7 has not finished; no remaining distance.')
        remaining, contacted = self.approach_result
        if not contacted:
            final = remaining + CAP_GRIP_MAX_PAST_TOP_MM
            print(f'Final approach: up to +z {final:.0f} mm (handle top + {CAP_GRIP_MAX_PAST_TOP_MM:g}) '
                  f'until the fingers touch the cap at {CAP_FINAL_APPROACH_VELOCITY:g} mm/s.', flush=True)
            contacted = self.cap_open_move([0.0, 0.0, final, 0.0, 0.0, 0.0],
                                           CAP_FINAL_APPROACH_VELOCITY, CAP_FINAL_APPROACH_ACCELERATION)
        if contacted:
            print(f'Touched the cap; backing off {CAP_CONTACT_BACKOFF_MM:g} mm.', flush=True)
            self.move_tool_relative_position([0.0, 0.0, -CAP_CONTACT_BACKOFF_MM, 0.0, 0.0, 0.0],
                                             CAP_FINAL_APPROACH_VELOCITY, CAP_FINAL_APPROACH_ACCELERATION)
        else:
            print('No contact within the maximum depth; gripping there.', flush=True)
        self.final_approach_done = True
        return True

    def cap_step_grip(self) -> bool:
        """9. Compliance on, close the fingers, check the grip (compliance stays on for step 10)."""
        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        self.cap_compliance_on = True
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            self.grip_close()
            if CAP_GRIP_CHECK_ENABLED:
                gripped, state = self.check_grip()
                print(f'Grip check: {state.describe()}', flush=True)
                if not gripped:
                    self.grip_open()
                    raise RuntimeError(
                        f'Cap handle not gripped ({state.describe()}; need grip detected and '
                        f'width >= {CAP_GRIP_MIN_WIDTH_MM:g} mm). Opened the gripper; not unscrewing.'
                    )
        except BaseException:
            self.release_cap_compliance()
            raise
        return True

    def cap_step_unscrew(self) -> bool:
        """10. Turn the tool CAP_UNSCREW_DEG about z, then compliance off."""
        try:
            self.check_pause()
            self.start_tool_relative_position([0.0, 0.0, 0.0, 0.0, 0.0, CAP_UNSCREW_DEG],
                                              CAP_ROTATE_VELOCITY, CAP_ROTATE_ACCELERATION)
            self.wait_for_motion()
        finally:
            self.release_cap_compliance()
        return True

    def cap_step_pull_out(self) -> bool:
        """11. Back off CAP_RETRACT_DISTANCE, check the grip again, switch to CAP_TCP."""
        self.move_tool_relative_position([0.0, 0.0, -CAP_RETRACT_DISTANCE, 0.0, 0.0, 0.0],
                                         CAP_RETRACT_VELOCITY, CAP_RETRACT_ACCELERATION)
        if CAP_GRIP_CHECK_ENABLED:
            gripped, state = self.check_grip()
            print(f'Grip check after removal: {state.describe()}', flush=True)
            if not gripped:
                raise RuntimeError(f'Cap was lost while removing it ({state.describe()}).')
        self.clear_markers()  # 성공하면 지운다 (오류로 멈추면 어디를 향했는지 볼 수 있게 남긴다)
        self.select_cap_tcp()  # 이제부터 TCP = 쥔 캡 끝
        return True

    def release_cap_compliance(self) -> None:
        """Turn compliance off if step 9 turned it on."""
        if getattr(self, 'cap_compliance_on', False):
            self.release_compliance()
            self.cap_compliance_on = False

    # --- 7단계 접근 1회 (robot_motion.approach_cap_with_camera 의 반복 한 번을 그대로 옮김) ---

    def new_servo_state(self) -> dict:
        return {
            'step': 0, 'remaining': None, 'final_checks': 0, 'previous_rz': None, 'growing': 0,
            'last_rz_command': 0.0, 'flipped': False,
            'handle_seen': self.cap_handle_aligned,  # 5단계에서 이미 손잡이 각도로 돌렸으면 True
        }

    def servo_once(self, st: dict):
        """One measure + move. Returns None to go on, or (remaining mm to the handle top, contacted)."""
        from robo_shot_bridge.cap_vision import CapVisionError

        if st['step'] >= CAP_SERVO_MAX_STEPS:
            return st['remaining'], False
        step = st['step']
        st['step'] += 1
        try:
            x_mm, y_mm, z_mm, rz = self.measure_cap_target()
            st['handle_seen'] = True
        except CapVisionError as error:
            box = None
            if CAP_BOX_FIRST:
                try:
                    box = self.measure_cap_box_target()
                except CapVisionError:
                    box = None
            if box is not None:
                # 손잡이는 가려졌지만 캡 박스는 보인다 → 캡 박스 중심으로 옆 보정 + 전진 (회전 없음)
                bx, by, bz = box
                advance = max(0.0, min(CAP_SERVO_STEP_MM, bz - CAP_SERVO_STOP_MM))
                print(f'Servo {step}: handle not found ({error}); cap box at ({bx:+.1f}, {by:+.1f}, {bz:.0f}) mm '
                      f'-> move x {bx:+.1f} y {by:+.1f} z +{advance:.0f}', flush=True)
                if advance <= 0.0 and math.hypot(bx, by) <= CAP_SERVO_TOLERANCE_MM:
                    if not st['handle_seen']:
                        raise RuntimeError(
                            'Reached the cap using only the cap box; the handle angle was never measured, '
                            'so the fingers cannot be aligned. Not gripping.'
                        ) from error
                    print('Servo: at the stop distance on the cap box; using the last handle angle.', flush=True)
                    return bz, False
                if self.cap_open_move([bx, by, advance, 0.0, 0.0, 0.0], CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION):
                    return bz - advance, True
                self._wait(CAP_SERVO_SETTLE_TIME)
                st['remaining'] = bz - advance
                st['last_rz_command'] = 0.0
                st['previous_rz'] = None
                return None
            if st['remaining'] is None:
                raise
            if abs(st['last_rz_command']) >= CAP_SERVO_FLIP_MIN_DEG and not st['flipped']:
                # 돌린 뒤 놓쳤으면 같은 손가락 각도가 되는 반대쪽(180°)으로 돌려 카메라가 캡을 보게 한다.
                flip = -math.copysign(180.0, st['last_rz_command'])
                print(f"Camera lost the handle after turning {st['last_rz_command']:+.1f} deg ({error}); "
                      f'turning {flip:+.0f} deg so the camera faces the cap.', flush=True)
                st['flipped'] = True
                st['last_rz_command'] = 0.0
                self.move_tool_relative_position([0.0, 0.0, 0.0, 0.0, 0.0, flip],
                                                 CAP_ROTATE_VELOCITY, CAP_ROTATE_ACCELERATION)
                self._wait(CAP_SERVO_SETTLE_TIME)
                st['previous_rz'] = None
                return None
            if not st['handle_seen']:
                # 손잡이 각도를 한 번도 못 쟀으면 손가락 각도를 모른다 → 들어가지 않는다
                raise RuntimeError(
                    f"Lost the cap with {st['remaining']:.0f} mm left and the handle angle was never measured, "
                    'so the fingers cannot be aligned. Not going in.'
                ) from error
            # 회전 때문이 아니면 가까워져 가린 것으로 보고 마지막 예측 거리로 이어 갑니다.
            print(f"Camera lost the handle ({error}); continuing with {st['remaining']:.0f} mm left.", flush=True)
            return st['remaining'], False
        # 돌릴수록 rz 오차가 커지면 회전 방향(CAP_SERVO_RZ_SIGN)이 틀린 것 → 더 돌지 않고 멈춘다.
        previous_rz = st['previous_rz']
        if previous_rz is not None and abs(rz) > previous_rz + 2.0 and abs(rz) >= CAP_SERVO_RZ_DEADBAND_DEG:
            st['growing'] += 1
            if st['growing'] >= 2:
                raise RuntimeError(
                    f'Cap handle angle error keeps growing ({previous_rz:.1f} -> {abs(rz):.1f} deg); '
                    'the rotation direction looks wrong. Flip CAP_SERVO_RZ_SIGN.'
                )
        else:
            st['growing'] = 0
        st['previous_rz'] = abs(rz)

        rz_command = CAP_SERVO_RZ_SIGN * rz
        if step > 0:
            rz_command *= CAP_SERVO_RZ_GAIN
        if abs(rz) < CAP_SERVO_RZ_DEADBAND_DEG:
            rz_command = 0.0
        if step > 0:  # 첫 회전은 한 번에 맞춘다
            rz_command = max(-CAP_SERVO_RZ_MAX_STEP_DEG, min(CAP_SERVO_RZ_MAX_STEP_DEG, rz_command))
        advance = max(0.0, min(CAP_SERVO_STEP_MM, z_mm - CAP_SERVO_STOP_MM))
        at_stop = advance <= 0.0
        print(f'Servo {step}: handle top at ({x_mm:+.1f}, {y_mm:+.1f}, {z_mm:.0f}) mm, rz err {rz:+.1f} '
              f'-> move x {x_mm:+.1f} y {y_mm:+.1f} z +{advance:.0f} rz {rz_command:+.1f}', flush=True)
        if at_stop and math.hypot(x_mm, y_mm) <= CAP_SERVO_TOLERANCE_MM and rz_command == 0.0:
            return z_mm, False  # 멈춤 거리에서 다시 재 봐도 맞음
        if at_stop:
            st['final_checks'] += 1
        if abs(x_mm) + abs(y_mm) + abs(rz_command) + advance > 0.5:
            st['last_rz_command'] = rz_command
            if self.cap_open_move([x_mm, y_mm, advance, 0.0, 0.0, rz_command],
                                  CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION):
                return z_mm - advance, True
            self._wait(CAP_SERVO_SETTLE_TIME)
        st['remaining'] = z_mm - advance
        if at_stop and st['final_checks'] > CAP_SERVO_FINAL_CHECKS:
            print(f'Servo: still off after {CAP_SERVO_FINAL_CHECKS} re-checks; using last correction.', flush=True)
            return st['remaining'], False
        if st['step'] >= CAP_SERVO_MAX_STEPS:
            return st['remaining'], False
        return None

    def cap_open(self) -> None:
        """Run steps 1-11 in a row (no key presses). Each repeating step is repeated until it says done."""
        for number, (_title, method_name) in enumerate(CAP_OPEN_STEPS, start=1):
            if number == 7:
                self.servo = None
            while not getattr(self, method_name)():
                pass

    # --- robot_motion.py 에서 그대로 복사한 보조 메서드 ---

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
        self.mark_target((base_to_tcp @ np.array([x_mm, y_mm, z_mm, 1.0]))[:3], 'handle')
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
        self.mark_target((base_to_tcp @ np.array([x_mm, y_mm, z_mm, 1.0]))[:3], 'cap')
        self.cap_vision.set_status(f'tcp->cap box {x_mm:+.1f},{y_mm:+.1f},{z_mm:.0f} mm')
        return x_mm, y_mm, z_mm

    def starts_at_cover_open_end(self) -> bool:
        """True when cap_open should start right where cover_open ended (no move to the start pose)."""
        # cover_open 이 성공해 끝난 관절값과 지금 관절값이 같으면 시작 자세로 옮기지 않는다. 한 번 쓰면 지운다.
        end, self.cover_open_end_joints = self.cover_open_end_joints, None
        if not CAP_OPEN_FROM_COVER_END or end is None:
            return False
        current = list(self.get_current_joint_positions())
        moved = max(abs(a - b) for a, b in zip(current, end))
        if moved > CAP_OPEN_FROM_COVER_END_TOL_DEG:
            print(f'Moved {moved:.1f} deg since cover_open ended; going to the cap start pose.', flush=True)
            return False
        if abs(current[4]) < CAP_OPEN_MIN_J5_DEG:
            # 손목 특이점 근처면 툴 힘이 0 으로 나와 접촉을 못 느낀다 (2026-12-03 실측: J5 4.3° 에서 65mm 들어가도 접촉 없음)
            # → 그 자리에서 시작하지 않고 기울인 시작 자세로 옮긴다.
            print(f'cover_open ended at |J5| {abs(current[4]):.1f} deg < {CAP_OPEN_MIN_J5_DEG:g} (near the wrist '
                  f'singularity; contact force is not reliable); going to the tilted cap start pose.', flush=True)
            return False
        print(f'Cap start: staying where cover_open ended {format_pose(current)}', flush=True)
        return True

    def move_to_tilted_cap_start(self) -> None:
        """Joint-move to COVER_START turned CAP_OPEN_TILT_DEG about the tool y axis (TCP point kept)."""
        # 캡이 놓인 자리에 따라 COVER_START 방향 그대로 캡을 정면에서 보면 J5 ≈ 0(손목 특이점)이 되고, 제어기가 툴 힘을
        # 0 으로 보내 힘 감시 이동이 멈춘다 (2026-12-03 실측: 캡 박스 중심으로 옮기는 동안 J5 16.9° → 0°).
        # J5 축이 툴 y 축과 거의 같아, 툴 y 로 기울인 만큼 J5 가 0 에서 멀어진다. 이후 이동은 이 기울기를 유지한다.
        # +15° 의 URDF 계산: 시작 J5 16.9° → 42.6°, 캡 앞 J5 1° → 28.9°, J3 120°·117°. (-15° 는 시작에서 J5 가 0 을 지나 J3 132°)
        from robo_shot_bridge import cap_vision as cv

        start = cv.zyz_pose_to_matrix(self.tcp_pose(poses.COVER_START))
        turn = math.radians(CAP_OPEN_TILT_DEG)
        rotate_y = np.array([[math.cos(turn), 0.0, math.sin(turn)], [0.0, 1.0, 0.0],
                             [-math.sin(turn), 0.0, math.cos(turn)]])
        start[:3, :3] = start[:3, :3] @ rotate_y
        pose = [float(v) for v in cv.matrix_to_zyz_pose(start)]
        current = self.get_current_joint_positions()
        target = self.nearest_joint_solution(pose, current)
        if target is None:
            raise RuntimeError(f'COVER_START tilted {CAP_OPEN_TILT_DEG:+g} deg about the tool y is not reachable '
                               f'({format_pose(pose)}); not moving.')
        if abs(target[2]) > CAP_OPEN_MAX_J3_DEG or abs(target[4]) < CAP_OPEN_MIN_J5_DEG:
            raise RuntimeError(f'Tilted start joints {format_pose(target)}: J3 must stay within '
                               f'{CAP_OPEN_MAX_J3_DEG:g} and |J5| above {CAP_OPEN_MIN_J5_DEG:g} deg; not moving.')
        print(f'Cap start: COVER_START tilted {CAP_OPEN_TILT_DEG:+g} deg about the tool y (keeps J5 away from 0): '
              f'{format_pose(current)} -> {format_pose(target)}', flush=True)
        self.move_joints(target, CAP_RETURN_JOINT_VELOCITY, CAP_RETURN_JOINT_ACCELERATION)
        self._wait(COVER_SETTLE_TIME)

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
            if self.cap_open_move(  # CAP_OPEN_USE_FORCE=False 면 힘을 읽지 않는다
                [x_mm, y_mm, 0.0, 0.0, 0.0, 0.0], CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION,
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

    def cap_open_move(self, increments, velocity, acceleration) -> bool:
        """cap_open tool-relative move. Watches the force only when CAP_OPEN_USE_FORCE; returns True on contact."""
        # CAP_OPEN_USE_FORCE 가 False 면 힘을 읽지 않고 그냥 움직인다 (접촉 판정 없음 → 항상 False).
        if CAP_OPEN_USE_FORCE:
            return self.move_tool_watching_force(increments, velocity, acceleration, CAP_OPEN_CONTACT_FORCE_N)
        self.move_tool_relative_position(increments, velocity, acceleration)
        return False

    # robot_motion.py 와 같은 이름으로도 부를 수 있게 남긴다 (안에서는 단계 메서드를 쓴다)
    def choose_view_side(self) -> None:
        """Steps 4 and 5."""
        self.cap_step_view_measure()
        self.cap_step_view_turn()

    def approach_cap_with_camera(self):
        """Step 7 repeated until done; returns (remaining mm to the handle top, contacted)."""
        self.servo = None
        while not self.cap_step_approach_once():
            pass
        return self.approach_result


# 화면에 나오는 단계 이름 (한국어)과 메서드. 번호 = 목록 순서 (1부터).
CAP_OPEN_STEPS = (
    ('TCP 확인 + 시작 자세', 'cap_step_start_pose'),
    ('그리퍼 닫기 (손목 돌릴 때 문을 쓸지 않게)', 'cap_step_close_fingers'),
    ('캡 박스 중심으로 옆 이동 (1회, 최대 3회 반복)', 'cap_step_center_on_box'),
    ('손잡이 재기 + 축 위로 옆 이동 (못 보면 J6 180°)', 'cap_step_view_measure'),
    ('J6 회전: 손가락을 손잡이에 수직, 카메라 B쪽', 'cap_step_view_turn'),
    ('그리퍼 열기', 'cap_step_open_fingers'),
    ('접근 1회: 재기 → 옆 보정 + 전진 + rz (반복)', 'cap_step_approach_once'),
    ('마지막 진입: 남은 거리 + 25mm', 'cap_step_final_approach'),
    ('순응 ON + 그리퍼 닫기 + 잡기 확인', 'cap_step_grip'),
    ('돌려서 풀기 (툴 z -90°) + 순응 OFF', 'cap_step_unscrew'),
    ('50mm 빼기 + 잡기 확인 + CAP_TCP', 'cap_step_pull_out'),
)


# --- 단계 실행 화면 (s: 다음 동작, b: 이전 동작, p: 멈춤, q: 끝) ---

WINDOW = 'cap_open steps'
VIDEO_WIDTH = 960  # 영상 폭(px)
PANEL_WIDTH = 560  # 오른쪽 단계 목록 폭(px)
FONT_PATHS = (
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/nanum/NanumGothic.ttf',
)
KEY_HELP = 's 다음 동작 · b 이전 동작 · p 멈춤 (ESC/스페이스도) · q 끝'


class StepRunner:
    """Runs CAP_OPEN_STEPS one key press at a time over the YOLO preview of CapHandleVision.

    두산 API 는 작업 스레드 하나에서만 부른다. 화면 스레드(메인)는 키를 읽어 작업 스레드에 단계를 맡기고,
    p 는 pause_event 만 켠다 (정지 명령은 작업 스레드가 보낸다).
    """

    def __init__(self, robot):
        import queue
        import threading

        self.robot = robot
        self.index = 0  # 지금 실행할 단계 (0부터)
        self.state = '대기'  # 대기 / 실행 중 / 멈추는 중
        self.message = 's 를 누르면 1단계를 실행합니다.'
        self.done = [False] * len(CAP_OPEN_STEPS)
        self.repeat = 0  # 같은 단계를 몇 번째 하는지 (반복 단계)
        self.robot.pause_event = threading.Event()
        self.robot.reset_cap_open_state(1)
        self.commands = queue.Queue()
        self.busy = threading.Event()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()
        self._font = self._load_font()

    # 작업 스레드: 두산 API 는 여기서만
    def _work(self) -> None:
        while True:
            command = self.commands.get()
            if command is None:
                return
            if command == 'release':
                self._safe(self.robot.release_cap_compliance)
                continue
            self._run_step(command)

    def _run_step(self, index: int) -> None:
        from robo_shot_bridge.cap_vision import CapVisionError

        title, method_name = CAP_OPEN_STEPS[index]
        self.busy.set()
        self.state = '실행 중'
        self.message = f'{index + 1}. {title}'
        print(f'\n=== step {index + 1}/{len(CAP_OPEN_STEPS)}: {method_name} ===', flush=True)
        self._mark(f'start {method_name}')
        try:
            finished = getattr(self.robot, method_name)()
        except StepPaused as error:
            print(f'Paused: {error}', flush=True)
            self.message = f'{index + 1}단계 멈춤. s: 이 단계 다시 · b: 이전 단계'
        except (NotImplementedError, RuntimeError, CapVisionError) as error:
            print(f'{method_name} stopped: {error}', flush=True)
            self.message = f'{index + 1}단계 실패: {error}'
        except Exception as error:  # noqa: BLE001 - 예상 못한 오류로 화면이 죽지 않게
            import traceback

            traceback.print_exc()
            self._safe(self.robot.stop_motion)
            self.message = f'{index + 1}단계 오류: {type(error).__name__}: {error}'
        else:
            if finished:
                self.done[index] = True
                self.repeat = 0
                if index + 1 < len(CAP_OPEN_STEPS):
                    self.index = index + 1
                    self.message = f'{index + 1}단계 끝. s: {index + 2}단계'
                else:
                    self.message = 'cap_open 11단계 모두 끝 (TCP = CAP_TCP). q 로 끝내세요.'
                print(f'{method_name} done.', flush=True)
            else:
                self.repeat += 1
                self.message = f'{index + 1}단계 {self.repeat}회 했음. s: 한 번 더 (끝나면 자동으로 다음 단계)'
                print(f'{method_name}: not finished yet; press s to repeat.', flush=True)
        finally:
            self._mark(f'end {method_name}')
            self.state = '대기'
            self.busy.clear()

    def _mark(self, text: str) -> None:
        mark_event = getattr(self.robot.cap_vision, 'mark_event', None)
        if mark_event is not None:
            mark_event(text)

    @staticmethod
    def _safe(function) -> None:
        try:
            function()
        except BaseException as error:  # noqa: BLE001
            print(f'{getattr(function, "__name__", function)} failed ({type(error).__name__}: {error}). '
                  'Use the emergency stop if the robot is still moving.', flush=True)

    # 키 처리 (화면 스레드)
    def on_key(self, key: int) -> bool:
        """Handle one key; return False to quit."""
        if key in (ord('p'), 27, 32):  # p, ESC, 스페이스
            if self.busy.is_set():
                self.robot.pause_event.set()
                self.state = '멈추는 중'
                self.message = '멈추는 중... (로봇 정지 명령을 보냅니다)'
            return True
        if key == ord('q'):
            if self.busy.is_set():
                self.robot.pause_event.set()
                self.message = '멈춘 뒤 끝냅니다...'
                return True  # 멈춘 다음 q 를 한 번 더
            return False
        if self.busy.is_set():
            return True  # 실행 중에는 p·q 만 받는다
        if key == ord('s'):
            self.robot.pause_event.clear()
            self.commands.put(self.index)
            self.busy.set()  # 작업 스레드가 시작하기 전에 s 가 두 번 들어가지 않게
        elif key == ord('b'):
            if self.index == 0:
                self.message = '1단계가 처음입니다.'
            else:
                self.index -= 1
                self.repeat = 0
                for i in range(self.index, len(CAP_OPEN_STEPS)):
                    self.done[i] = False
                self.robot.reset_cap_open_state(self.index + 1)
                self.message = f'{self.index + 1}단계로 돌아왔습니다 (로봇은 안 움직임). s: 이 단계 실행'
        return True

    def close(self) -> None:
        """Wait for the running step, turn compliance off if it is on, stop the worker."""
        self.robot.pause_event.set()
        while self.busy.is_set():
            time.sleep(0.05)
        self.commands.put('release')
        self.commands.put(None)
        self.worker.join(timeout=10.0)

    # 화면 그리기
    @staticmethod
    def _load_font():
        try:
            from PIL import ImageFont
        except ImportError:
            return None
        for path in FONT_PATHS:
            try:
                return {size: ImageFont.truetype(path, size) for size in (18, 22)}
            except OSError:
                continue
        return None

    def render(self, video):
        import cv2

        if video is None:
            video = np.zeros((540, VIDEO_WIDTH, 3), np.uint8)
            cv2.putText(video, 'waiting for the camera...', (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
        h, w = video.shape[:2]
        if w != VIDEO_WIDTH:
            video = cv2.resize(video, (VIDEO_WIDTH, int(h * VIDEO_WIDTH / w)))
        height = max(video.shape[0], 40 + 34 * len(CAP_OPEN_STEPS) + 150)
        canvas = np.zeros((height, VIDEO_WIDTH + PANEL_WIDTH, 3), np.uint8)
        canvas[:video.shape[0], :VIDEO_WIDTH] = video
        lines = [(f'cap_open  [{self.state}]', (255, 255, 0), 22)]
        for i, (title, _) in enumerate(CAP_OPEN_STEPS):
            mark = '>>' if i == self.index else ('OK' if self.done[i] else '  ')
            color = (0, 255, 255) if i == self.index else ((120, 255, 120) if self.done[i] else (220, 220, 220))
            lines.append((f'{mark} {i + 1:>2}. {title}', color, 18))
        lines.append(('', (0, 0, 0), 18))
        lines.extend(self._wrap(self.message, 30, (255, 255, 255)))
        lines.append(('', (0, 0, 0), 18))
        lines.append((KEY_HELP, (200, 200, 255), 18))
        self._draw_lines(canvas, VIDEO_WIDTH + 14, 12, lines)
        return canvas

    @staticmethod
    def _wrap(text, width, color):
        return [(text[i:i + width], color, 18) for i in range(0, max(len(text), 1), width)]

    def _draw_lines(self, canvas, x, y, lines) -> None:
        import cv2

        if self._font is None:  # 한글 글꼴이 없으면 번호만 영어로
            for text, color, size in lines:
                ascii_text = text.encode('ascii', 'ignore').decode()
                cv2.putText(canvas, ascii_text, (x, y + size), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 1, cv2.LINE_AA)
                y += size + 12
            return
        from PIL import Image, ImageDraw

        panel = Image.fromarray(canvas[:, x - 14:, ::-1].copy())
        draw = ImageDraw.Draw(panel)
        for text, color, size in lines:
            draw.text((14, y), text, font=self._font[size], fill=tuple(int(c) for c in color[::-1]))
            y += size + 12
        canvas[:, x - 14:] = np.asarray(panel)[:, :, ::-1]

    def loop(self, vision) -> None:
        import cv2

        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
        print('cap_open steps:', flush=True)
        for i, (title, method_name) in enumerate(CAP_OPEN_STEPS, start=1):
            print(f'  {i:>2}. {method_name}', flush=True)
        print(f'Keys (in the "{WINDOW}" window): s next, b back, p stop (ESC/space too), q quit', flush=True)
        while True:
            video = vision._last_preview  # 미리보기 스레드가 그린 YOLO 검출 화면
            cv2.imshow(WINDOW, self.render(None if video is None else video.copy()))
            key = cv2.waitKey(50) & 0xFF
            if key != 255 and not self.on_key(key):
                break
        cv2.destroyWindow(WINDOW)
        cv2.waitKey(1)


def main() -> int:
    """ros2 run robo_shot_bridge cap_open_steps [--record]"""
    import argparse
    import os

    from robo_shot_bridge.cap_vision import CapHandleVision
    from robo_shot_bridge.robot_control import ROBOT_ID, ROBOT_MODEL
    from robo_shot_bridge.robot_motion import robot_session

    parser = argparse.ArgumentParser(description='cap_open step by step (s next, b back, p stop, q quit).')
    parser.add_argument('--record', action='store_true', help='record the YOLO preview video')
    args = parser.parse_args()
    if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY')):
        print('No display: this tool needs a window for the keys and the YOLO video.')
        return 1

    print('WARNING: s sends real robot motion commands. Keep the emergency stop within reach.', flush=True)
    with robot_session(ROBOT_ID, ROBOT_MODEL) as robot:
        robot.__class__ = CapOpenMotion  # robot_motion.py 를 바꾸지 않고 이 파일의 cap_open 단계를 쓴다
        # 창은 이 파일이 띄운다 (preview 스레드는 YOLO 검출 화면만 그린다: window=False)
        vision = CapHandleVision(ROBOT_ID, preview=True, window=False)
        robot.cap_vision = vision
        runner = None
        try:
            if args.record:
                vision.start_recording()
            runner = StepRunner(robot)
            runner.loop(vision)
        except KeyboardInterrupt:
            print('\nCtrl+C: stopping.', flush=True)
        finally:
            if runner is not None:
                runner.close()
            robot.cap_vision = None
            vision.destroy()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
