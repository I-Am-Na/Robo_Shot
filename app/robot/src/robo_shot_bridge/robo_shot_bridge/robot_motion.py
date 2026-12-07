"""ROS 2 motion interface for the Doosan M0609 robot."""
# 두산 M0609 로봇을 위한 ROS 2 모션 인터페이스입니다.

from contextlib import contextmanager
import csv
from datetime import datetime
import json
import math
from pathlib import Path
import sys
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
CAP_CONTACT_FORCE_N = 4.0  # (cap_close) 밀어 넣다가 미는 반대쪽 힘이 이만큼 늘면 접촉으로 보고 멈춘다(N). 3 → 4 (2026-12-03 사용자 요청)
CAP_OPEN_USE_FORCE = False  # False 면 cap_open 의 모든 이동에서 힘을 읽지 않는다 (2026-12-03 사용자 요청: 특이점 근처라 힘이 0 으로 와 멈춤)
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
# --- cap_open (2026-12-03 판: cap_open_1203.zip 의 wrist_cap_open.py 를 옮김. 예전 방식은 cap_open_old) ---
# 0) CAP_OPEN_START_J 로 관절 이동  1) 상태 초기화
# 2) 그리퍼 닫기 + (베이스 +y 42mm + 카메라 J6 90° + 베이스 ry -14°) 를 한 번의 관절 이동 (J5 ≈ 2° → 약 -28°: 힘 감지가 된다)
# 3) 손잡이 7장 재기 → 막대 각도로 손가락 돌리기(J6, 한 번만) → 목표 보정(CAP_OPEN_TARGET_OFFSET_MM) 적용
# 4) 10cm 씩 내려가며 옆 보정 (못 보면 베이스 좌표로 기억한 위치) → 손잡이 윗면 40mm 앞
# 5) 그리퍼 20mm 열기 + 가까이서 다시 재서 옆만 보정 (최대 10mm)
# 6) 툴 z 로 밀어 넣기: 최대 손잡이 윗면 + 50mm, 힘 5N 감지되면 그 자리에서 멈춤 (못 느끼면 잡지 않고 멈춤)
# 7) 순응 ON + 그리퍼 닫기 + 폭으로 잡기 확인   8) 툴 z -90° 돌려 풀기 + 순응 OFF   9) 50mm 빼기 + 잡기 확인 → CAP_TCP
# 원본의 사람 확인(4단계 s)·마우스 클릭 보정은 없다 (2026-12-03 사용자 결정: 자동 진행 + 저장값).
# 카메라 좌표: T_gripper2camera.npy (그리퍼 TCP 240mm → 카메라) = app/robot/config/nozzle_T_gripper2camera.npy
CAP_OPEN_START_J = [10.95, 0.61, 123.17, 20.98, 2.13, 59.56]  # 0단계 시작 자세 (2026-12-03 사용자 지정)
CAP_OPEN_START_TOL_DEG = 3.0  # 지금 관절과 시작 자세의 차이 합이 이보다 작으면 움직이지 않는다
CAP_OPEN_START_VELOCITY, CAP_OPEN_START_ACCELERATION = 30.0, 30.0
CAP_OPEN_SHIFT_MM = (0.0, 42.0, 0.0)  # 2단계 이동 (베이스 x, y, z mm)
CAP_OPEN_SHIFT_FRAME = 'base'  # 'base' 또는 'tool'
CAP_OPEN_VIEW_TURN_DEG = 90.0  # 2단계 카메라 회전 (툴 z = J6). 돌린 뒤 캡이 화면 가운데 쪽으로 오면 부호가 맞다
CAP_OPEN_ALIGN_RY_DEG = -14.0  # 2단계 ry 정렬 (도). J3 한계 알람이 나면 줄인다 (예: -12)
CAP_OPEN_ALIGN_RY_FRAME = 'base'  # 'base' 또는 'tool'
CAP_OPEN_ALIGN_MAX_J3_DEG = 134.0  # 2단계 한 번 이동 허용 J3 (정렬 직후 약 133.4°)
CAP_OPEN_ALIGN_MAX_JUMP_DEG = 60.0  # 2단계 한 번 이동에서 J1~J5 가 이보다 크게 바뀌면 나눠서 움직인다
CAP_OPEN_TURN_VELOCITY, CAP_OPEN_TURN_ACCELERATION = 20.0, 20.0  # J6 회전·2단계 관절 이동 (도/s)
CAP_OPEN_ROTATE_TCP_VELOCITY = 20.0  # 2단계를 나눠 갈 때 TCP 점 중심 ry 회전 (mm/s, 도/s)
CAP_OPEN_FINGER_AXIS_DEG = 0.0  # TCP XY 평면에서 손가락이 닫히는 방향 (도, TCP +X 기준)
CAP_OPEN_RZ_MIN_DEG = 1.0  # 3단계: 이보다 작은 각도는 돌리지 않는다
CAP_OPEN_DETECT_CONF = 0.4  # 캡 박스(fuel_cap_attached) 신뢰도
CAP_OPEN_OBB_CONF = 0.25  # 손잡이 OBB 신뢰도 (2026-12-04 사용자 요청, 0.4 → 0.25)
CAP_OPEN_MEASURE_FRAMES = 7  # 여러 장 중앙값 (한 장이라도 보이면 진행)
CAP_OPEN_SETTLE_TIME = 0.5  # 멈춘 뒤 흔들림 가라앉을 때까지 (s)
CAP_OPEN_DEPTH_PATCH = 2  # depth: 점 주변 (2*2+1)^2 의 0 아닌 값 중앙값
CAP_OPEN_BAR_SAMPLE = 0.35  # 막대 3D 방향: 중심에서 긴 변의 ±35% 지점 두 곳의 depth
CAP_OPEN_HANDLE_JUMP_MM = 20.0  # 기억한 손잡이(베이스)와 이보다 다르면 튄 값으로 보고 기억값을 쓴다
CAP_OPEN_HANDLE_JUMP_ACCEPT = 2  # 다른 값이 이 횟수 연속이면 실제로 바뀐 것으로 받아들인다
CAP_OPEN_TARGET_OFFSET_MM = (-0.25, -6.69)  # 목표 = 막대 중앙 + 이 보정 (TCP x, y mm, 3단계 정렬 뒤). zip 의 cap_target_offset.json
CAP_OPEN_APPROACH_STEP_MM = 100.0  # 4단계 한 번에 내려가는 거리
CAP_OPEN_APPROACH_MAX_MOVES = 6
CAP_OPEN_STOP_MM = 40.0  # 손잡이 윗면 앞 이 거리에서 멈춤
CAP_OPEN_NEAR_FIX_MAX_MM = 10.0  # 5단계 가까이서 잰 옆 보정이 이보다 크면 잘못 본 것으로 보고 안 움직인다
CAP_OPEN_MOVE_VELOCITY, CAP_OPEN_MOVE_ACCELERATION = 20.0, 20.0  # 옆 이동·내려가기 (mm/s)
CAP_OPEN_CONTACT_N = 5.0  # 4·5·6단계: 힘 변화(3축 크기)가 이 이상이면 닿음 → 정지
CAP_OPEN_ABORT_N = 25.0  # 이 이상이면 즉시 정지 (오류)
CAP_OPEN_FORCE_SETTLE_MM = 3.0  # 출발 직후 이 거리까지는 힘 판정을 안 한다 (가속 구간)
CAP_OPEN_FORCE_REST_SAMPLES = 7  # 출발 전 정지 상태 힘 = 이 개수의 중앙값
CAP_OPEN_FORCE_WINDOW = 15  # 움직이는 동안 최근 이 개수의 중앙값으로 판정
CAP_OPEN_PUSH_PAST_TOP_MM = 50.0  # 6단계 최대 밀어 넣기 (손잡이 윗면 기준)
CAP_OPEN_FINAL_VELOCITY, CAP_OPEN_FINAL_ACCELERATION = 8.0, 10.0
CAP_OPEN_GRIP_OPEN_MM = 20.0  # 5단계 그리퍼 폭 (손잡이보다 넓게, 문에 안 닿게)
CAP_OPEN_GRIP_MIN_MM = 12.5  # 닫은 뒤 폭(reg 267)이 이보다 커야 '잡음' (빈 손 10.5 + 2). 실물 확인 필요
CAP_OPEN_COMPLIANCE_STIFFNESS = (1500.0, 1500.0, 1500.0, 100.0, 100.0, 100.0)
CAP_OPEN_COMPLIANCE_SETTLE_TIME = 0.5
CAP_OPEN_UNSCREW_DEG = -90.0
CAP_OPEN_ROTATE_VELOCITY, CAP_OPEN_ROTATE_ACCELERATION = 30.0, 30.0
CAP_OPEN_RETRACT_MM = 50.0
CAP_OPEN_RETRACT_VELOCITY, CAP_OPEN_RETRACT_ACCELERATION = 20.0, 20.0
# --- cover_open (wrist_cover_open.py 이식: 닫힌 커버의 '누르는 곳'을 보고, 힘 기준으로 눌러 연다) ---
# 1) 그리퍼를 닫고 HOME(준비 자세)을 거쳐 COVER_START 로 → 손목 AI 로 닫힌 커버 확인 + 누르는 곳 위치(깊이) + 커버 평면 법선
# 2) 누르는 곳 앞 COVER_MID_MM 로 관절 이동 → 다시 보고 위치 보정
# 3) 누르는 곳 앞 COVER_APPROACH_MM 로 접근 → 6mm 앞에서 1mm 씩 전진하며 힘을 본다 → COVER_PRESS_TARGET_N 에 닿으면 2mm 빼서 힘을 푼다
# 4) 뒤로 빠진 자리(누르는 곳 앞 COVER_MID_MM)에서 커버가 열렸는지 확인하고 거기서 끝낸다
# 자세(rx, ry, rz)는 COVER_START 그대로, 접근·누르는 방향은 커버 면 법선과 수평의 COVER_LEVEL 비율 섞음. 정면 회전(FACE_DOOR)은 옮기지 않았다.
COVER_CLOSE_BACKOFF_MM = 100.0
# cover_close_push: 손끝이 누르는 곳에 닿은 자리(cover_close_touch 끝)에서 직각으로 옮겨 커버를 민다.
# 2026-12-03 사용자 지정 순서: 툴 z +40mm (순응 제어) → 툴 x 60mm → 툴 z +70mm (순응 제어 없이) → 순응 제어로 밀다가 5N 이면 멈춤 → 툴 -z 로 뺀다.
COVER_CLOSE_IN_MM = 40.0  # 툴 x 로 옮기기 전에 툴 +z 로 더 들어가는 거리 (사용자 지정). 누르는 곳에 닿은 채라 순응 제어로 간다. 0 이면 건너뜀
COVER_CLOSE_SIDE_MM = -60.0  # 툴 x (부호는 2026-12-03 t 로 맞춘 방향 그대로)
COVER_CLOSE_FORWARD_MM = 70.0  # 툴 z, 순응 제어 없이 가는 거리 (10 → 70, 사용자 지정)
COVER_CLOSE_PUSH_FORCE_N = 8.0  # 시작 전 대비 베이스 기준 힘 변화 크기가 이 이상이면 멈춘다 (6 → 5, 사용자 지정). 5 → 8 (2026-12-04 사용자 요청: 커버가 안 걸리고 다시 열림)
COVER_CLOSE_PUSH_MAX_MM = 40.0  # TODO: 확정 필요. 1mm 씩 힘을 보며 미는 최대 거리 (cover_open 방식)
COVER_CLOSE_RETRACT_MM = 50.0  # TODO: 확정 필요. 멈춘 뒤 툴 -z 로 빼는 거리
COVER_CLOSE_TOUCH_FORCE_N = 3.0  # TODO: 확정 필요. 손끝이 누르는 곳에 닿았다고 볼 미는 반대쪽 힘 (커버는 힌지 스프링만 버틴다)
COVER_CLOSE_TOUCH_PAST_MM = 15.0  # 잰 누르는 곳을 지나 접촉을 찾는 최대 거리
COVER_CLOSE_TOUCH_VELOCITY = 10.0
COVER_CLOSE_TOUCH_ACCELERATION = 10.0
COVER_CLOSE_TOUCH_MIN_START_MM = 25.0  # 출발 흔들림(약 11mm)은 판정하지 않으므로 손끝이 이보다 멀리서 출발해야 한다  # cover_close: 보기 자세로 가기 전에 툴 -z 로 물러나는 거리 (사용자 지정)
COVER_CLOSED_MAX_WIDTH_MM = 5.0  # 시작할 때 그리퍼 폭이 이보다 크면 닫히지 않은 것으로 보고 멈춘다
COVER_VELOCITY = 30.0  # 일반 이동 (mm/s)
COVER_ACCELERATION = 30.0
COVER_PUSH_VELOCITY = 5.0  # 전진·후퇴 (아주 느리게)
COVER_PUSH_ACCELERATION = 5.0
COVER_OPEN_SPEED_SCALE = 1.5  # cover_open 의 모든 이동 속도·가속도에 곱한다 (2026-12-03 사용자 요청 +50%). cover_close 는 그대로
COVER_MID_MM = 120.0  # 다시 볼 거리 (툴 z, mm). 0 이하면 건너뜀
COVER_APPROACH_MM = 50.0  # 누르는 곳 앞에서 멈출 거리 (mm)
# 2025-12-01 실험: 손끝이 계산보다 약 22mm 더 가야 닿음, 닿은 뒤 눌러서 열림, 최대 13N
COVER_TIP_SHORT_MM = 20.0  # 실제 손끝이 TCP(240mm) 보다 짧은 거리 (mm). 펜던트 TCP 를 고치면 0
COVER_PRESS_TARGET_N = 1.0  # 이 힘에 닿으면 누르기 끝 → 힘 빼고 후퇴 (사용자 요청 10→5→3→2→1. 예전 실험에서는 9~13N 에서 열림)
COVER_PRESS_STEP_MM = 1.0  # 한 번에 전진할 거리 (힘을 자주 보려고 작게)
COVER_CONTACT_N = 4.0  # 힘 변화가 이 이상이면 '닿음'
COVER_ABORT_N = 25.0  # 힘 변화가 이 이상이면 즉시 중단·후퇴
COVER_MAX_EXTRA_MM = 25.0  # 표면에서 최대 전진 거리 (mm)
COVER_LEVEL = 0.5  # 접근 경로: 0 = 커버 면에 수직(위에서 비스듬히), 1 = 바닥과 수평
COVER_DOWN_MM = 3.0  # 누르는 곳 중심보다 커버 면을 따라 아래로 내려서 누를 거리 (mm)
COVER_MAX_DISTANCE_MM = 600.0  # 누르는 곳이 TCP 에서 이보다 멀면 비정상으로 멈춘다
COVER_PLANE_MAX_RESIDUAL_MM = 5.0  # 커버 평면 잔차가 이보다 크면 평면을 못 믿는다
COVER_PLANE_MAX_ANGLE_DEG = 45.0  # 법선이 툴 z 반대와 이보다 벌어지면 못 믿는다
MARKER_AIM_COLOR = (0, 0, 255)  # 미리보기 십자가 색 (BGR): 목표=빨강, 손끝 축=하늘, 거치대 중심=노랑
MARKER_AXIS_COLOR = (255, 255, 0)
MARKER_HOLDER_COLOR = (0, 255, 255)
COVER_SETTLE_TIME = 0.5  # 멈춘 뒤 영상을 보기 전에 기다리는 시간(s)
COVER_CLOSE_PUSH_FRAMES = 10  # cover_close: 열린 커버의 누르는 곳을 찾을 프레임 수 (평소 5의 2배)
COVER_PUSH_MIN_FOUND = 1  # door_push_point 는 (cover_open·cover_close 모두) 이만큼만 잡히면 쓴다

# --- cap_store (뺀 캡을 들고 거치대로) ---
# 0) cap_open 이 캡을 빼고 쥔 것을 확인하면 TCP 를 CAP_TCP(그리퍼 TCP + 툴 z 25mm, 쥔 캡 끝)로 바꾼다
# 1) COVER_START 로 관절 이동(movej). 역기구학 해 중 지금 관절에서 가장 적게 움직이는 해로 간다 (직선 이동은 손목 특이점 근처라 멈춘다)
# 2) 베이스 +z 로 CAP_STORE_LIFT_MM 올라간 뒤, 그 자리에서 방향만 poses.CAP_STORE_VIEW 의 방향으로 돌리고,
#    poses.CAP_STORE_VIEW_J 로 내려온다 (모두 관절 이동. 역기구학이 안 풀리는 단계만 직선 이동)
# 3) 툴 z 로 CAP_STORE_VIEW_FLIP_DEG(-45°) 돌려(J6) 거치대(cap_holder)를 본다
# 4) 멈춰서 거치대 박스 중심을 깊이로 재고 → 옆 보정 + 조금 전진을 반복 (기울기는 그대로)
# 5) CAP_STORE_SERVO_STOP_MM 에서 마지막으로 맞춘 뒤, 거치대 앞 CAP_STORE_FINAL_GAP_MM 까지 곧게 들어간다 (힘 변화 감시)
# 저장된 자세(COVER_START, CAP_STORE_VIEW)는 그리퍼 TCP 기준이라 CAP_TCP 일 때는 tcp_pose() 로 바꿔 쓴다.
CAP_RETURN_JOINT_VELOCITY = 30.0  # COVER_START 로 관절 이동할 때 속도(도/s). 캡을 쥐고 있어 느리게
CAP_RETURN_JOINT_ACCELERATION = 30.0
WRAPPING_JOINTS = (0, 3, 5)  # ±360° 범위라 360° 차이 나는 값이 같은 자세인 관절 (J1, J4, J6)
JOINT_TRAVEL_WEIGHTS = (3.0, 3.0, 3.0, 1.5, 1.0, 1.0)  # 해 고르기: 팔(J1~J3)이 덜 움직이는 해를 우선, 손목은 J4 를 덜 휘두르게
CAP_STORE_LIFT_MM = 200.0  # COVER_START 에서 베이스 +z 로 올라갈 거리(mm)
CAP_STORE_VIEW_VELOCITY = 30.0  # 올라가기·제자리 회전·내려오기 속도(mm/s, 도/s)
CAP_STORE_VIEW_ACCELERATION = 30.0
CAP_STORE_VIEW_FLIP_DEG = -45.0  # CAP_STORE_VIEW 에서 거치대를 보기 전에 툴 z 로 돌리는 각도 (180 → -45, 사용자 요청)
CAP_STORE_HOLDER_CLASSES = ('cap_holder',)  # 손목 모델에서 거치대 클래스
CAP_STORE_TRIM_MM = (0.0, 0.0)  # 거치대 정렬 실측 보정 (TCP x, y mm). 캡이 거치대 옆으로 치우치면 맞춘다
CAP_STORE_SERVO_STEP_MM = 20.0  # 한 번 잰 뒤 툴 +z 로 나아가는 최대 거리(mm)
CAP_STORE_SERVO_STOP_MM = 60.0  # 캡 끝에서 거치대까지 이 거리에서 마지막으로 재고 맞춘다 (가까우면 캡에 가려 못 본다)
CAP_STORE_SERVO_MAX_STEPS = 12
CAP_STORE_SERVO_FINAL_CHECKS = 2  # 멈춤 거리에서 제자리 재측정 보정 최대 횟수
CAP_STORE_SERVO_TOLERANCE_MM = 2.0  # 멈춤 거리에서 옆 오차가 이 안이면 보정 끝
CAP_STORE_SERVO_VELOCITY = 20.0  # 보며 다가갈 때 속도(mm/s)
CAP_STORE_SERVO_ACCELERATION = 20.0
CAP_STORE_FINAL_GAP_MM = 10.0  # 마지막에 캡 끝이 잰 거치대 점보다 이만큼 앞에서 멈춘다(mm)
CAP_STORE_ENTER_VELOCITY = 10.0  # 마지막으로 곧게 들어갈 때 속도(mm/s)
CAP_STORE_ENTER_ACCELERATION = 10.0
CAP_STORE_CONTACT_FORCE_N = 8.0  # 다가가는 중 툴 힘 변화가 이 이상이면 멈춘다(N)
# 높이: 보기 회전 뒤 베이스 +z 로 CAP_STORE_START_RAISE_MM 올리고, 정렬하며 들어가는 동안 거치대 중심 기준 높이를
# 남은 거리에 비례해 CAP_STORE_END_RAISE_MM 까지 낮춘다 (정렬 목표 = 거치대 중심 + 베이스 z 높이)
# 6) 거치대 앞(중심 + CAP_STORE_END_RAISE_MM)에서 순응 제어를 켜고 툴 +z 로 천천히 밀어
#    주유구 커버에 닿는 힘(CAP_STORE_PUSH_FORCE_N)이 느껴지면 멈춘다
CAP_STORE_START_RAISE_MM = 25.0  # 보기 회전 뒤 베이스 +z 로 올리는 거리(mm)
CAP_STORE_END_RAISE_MM = 15.0  # 목표 높이: 잰 거치대 중심보다 15mm 위. 정렬·진입·거치대 위 자세 모두 이 높이 (10 → 20 → 15mm, 사용자 요청)
# 정렬 목표를 거치대 중심에서 베이스 x 로 이만큼 옮긴다(mm). 거치대가 옆으로 틀어져 있어 캡이 거치대 위에 오도록
# 2026-12-02 실물: +10mm. 들어가는 내내 같은 값을 쓴다.
CAP_STORE_BASE_X_OFFSET_MM = 10.0
# 정렬 목표를 베이스 z 로 이만큼 더 올린다(mm). 목표가 거치대보다 높아 10 → 0 (2026-12-02 사용자 요청: 거치대 위 1cm)
CAP_STORE_AIM_Z_TRIM_MM = 0.0
CAP_STORE_RAISE_VELOCITY = 10.0
CAP_STORE_RAISE_ACCELERATION = 10.0
# 정렬이 끝나면 거치대 앞이라 캡이 거치대 위에 못 온다. 손으로 맞춘 poses.CAP_STORE_HOLDER(캡이 거치대 바로 위, 거치대의 기울기)의
# 기울기(툴이 향하는 방향)만 따라간다. 툴 축 회전(rz)은 정렬 때 그대로 둔다 (놓기 전에 약 94° 도는 것을 없앰, 2026-12-02).
# 캡 끝은 그대로 두고 기울기만 먼저 맞춘 뒤, 그 위치까지 곧게(힘 감시) 들어간다 (2026-12-02: 정렬 끝 위치에서 약 74mm).
CAP_STORE_OVER_MAX_MM = 150.0  # 정렬 끝 위치에서 CAP_STORE_HOLDER 까지 이보다 멀면 정렬이 틀어진 것으로 보고 멈춘다
CAP_STORE_OVER_VELOCITY = 15.0
# 거치대 위 목표는 이번에 잰 거치대에서 계산한다 (저장 좌표를 x, y 로 쓰면 정렬과 어긋나 옆으로 18~48mm 움직였다):
#   조준점 = 잰 거치대 중심 + 베이스 (CAP_STORE_BASE_X_OFFSET_MM, 0, CAP_STORE_END_RAISE_MM)   ← 정렬의 aim 과 같은 점
#   목표   = 조준점에서 거치대 툴 z(CAP_STORE_HOLDER 기울기)의 수평 방향으로 CAP_STORE_OVER_DEPTH_MM 더 들어간 곳 (높이는 그대로)
CAP_STORE_OVER_DEPTH_MM = 50.0  # 거치대 중심보다 안쪽으로 더 들어갈 거리 (손으로 맞춘 자세에서 약 53mm 였다)
CAP_STORE_OVER_ACCELERATION = 15.0
CAP_STORE_PUSH_MAX_MM = 30.0  # 순응 제어로 미는 최대 거리(mm). 이 안에서 닿지 않으면 멈추고 알린다
CAP_STORE_PUSH_VELOCITY = 5.0  # 밀 때 속도(mm/s)
CAP_STORE_PUSH_ACCELERATION = 10.0
CAP_STORE_PUSH_FORCE_N = 0.35  # 미는 방향(툴 +z)의 반대쪽 힘이 이만큼 늘면 닿은 것으로 본다(N)
# 출발하면 닿지 않아도 힘이 2~3N 바뀐다 (2026-12-02 로그). 그래서 출발 뒤 SETTLE 초가 지난 다음 BASELINE 초 동안의 Fz 를
# 새 기준으로 삼는다. 로그에서 이렇게 하면 닿지 않은 이동의 반대 방향 변화는 최대 0.70N 이었다.
CAP_STORE_PUSH_SETTLE_S = 0.8
CAP_STORE_PUSH_BASELINE_S = 0.3
# 7) 닿으면 그리퍼를 열고(놓은 것 확인) → TCP 를 그리퍼 TCP 로 되돌리고 → 툴 -z 로 CAP_STORE_RETREAT_MM 물러난 것을 확인한 뒤 COVER_START 로
# 거치대 위 자세에서 툴 -z 로는 약 80mm 까지만 닿는다 (컨트롤러 ikin 실측 2026-12-02). 200mm 는 NOT REACHABLE 로 거부됐다.
CAP_STORE_RETREAT_MM = 70.0
CAP_STORE_RETREAT_TOLERANCE_MM = 5.0  # 물러난 뒤 실제 이동 거리가 이만큼 이상 모자라면 멈춘다
CAP_STORE_RETREAT_VELOCITY = 30.0
CAP_STORE_RETREAT_ACCELERATION = 30.0
# 물러난 자리에서 툴 z 로 180° 돌려 캡이 거치대에 걸렸는지 확인한 뒤 COVER_START 로
CAP_STORE_VERIFY_CLASS = 'fuel_cap_on_holder'  # 손목 모델의 '거치된 캡' 클래스
CAP_STORE_VERIFY_CONF = 0.5

# --- cap_store (색 점 + 티칭): holder_dots --teach 로 기록한 보기·A·B·C 자세를 거치대가 움직인 만큼 옮겨 실행 ---
# 자세는 TF 플랜지 4x4 로 저장돼 있어 TCP 설정과 상관없다. 이동할 때만 지금 TCP(툴 z 거리)로 바꾼다.
DOT_STORE_COUNT = 20  # 거치대 측정 프레임 수 (중앙값)
DOT_STORE_MAX_SHIFT_MM = 120.0  # 티칭 때보다 이 이상 움직였으면 잘못 잰 것으로 보고 멈춘다
DOT_STORE_MAX_HEIGHT_MM = 8.0  # 바닥에서만 움직이므로 높이가 이 이상 다르면 멈춘다
DOT_STORE_MAX_TURN_DEG = 25.0
DOT_STORE_APPROACH_VELOCITY = 20.0  # 보기 → A 위
# A 위로 이만큼(베이스 z) 올려 들어간 뒤 내려온다. 낮게 곧장 들어가면 캡 아래가 컵 모양 거치대 앞 테두리를 민다
DOT_STORE_ABOVE_MM = 35.0
DOT_STORE_INSERT_VELOCITY = 8.0  # A → B, B → C
DOT_STORE_FORCE_N = 8.0  # 이동 중 툴 힘 변화가 이 이상이면 멈춘다
DOT_STORE_SEAT_MAX_MM = 15.0  # B 에서 커버에 닿을 때까지 툴 +z 로 더 미는 최대 거리 (덜 들어가 캡이 뜨는 것 방지)
# 놓을 때 끝까지 열면 손가락 끝이 거치대에 닿아 이 폭까지만 연다 (캡 손잡이를 쥔 폭 약 10.9mm, 사용자 요청 15mm)
DOT_STORE_RELEASE_WIDTH_MM = 15.0
DOT_STORE_RELEASE_FORCE_N = 20.0
DOT_STORE_RELEASE_TOLERANCE_MM = 3.0  # 실측: 15mm 명령에 16.7mm 에서 멈춤
# 내려놓는 구간(A 위 → A → B): 아래에서 받치는 방향(베이스 +z)의 힘이 기준보다 늘면 멈춘다
DOT_STORE_DOWN_FORCE_N = 0.9
DOT_STORE_DOWN_VELOCITY = 5.0
DOT_STORE_DOWN_SETTLE_S = 0.8  # 출발 흔들림 (이 동안은 DOT_STORE_FORCE_N 충돌만 본다)
DOT_STORE_DOWN_BASELINE_S = 0.3  # 그 뒤 움직이면서 기준 힘을 평균낸다
DOT_STORE_DOWN_SAMPLES = 2  # 연속 이만큼 넘어야 접촉 (한 번 튄 값 무시)
DOT_STORE_DOWN_SEATED_MM = 8.0  # B 높이까지 이 안에서 닿으면 다 내려놓은 것으로 보고 밀기로 넘어간다
# cap_pick (거치대의 캡 집기, holder_dots --teach-pick)
# cap_pick 이동 속도 배율 (2026-12-03 사용자 요청 +50%). 커버까지 힘을 보며 미는 이동(push)은 바꾸지 않는다
CAP_PICK_SPEED_SCALE = 1.5
CAP_PICK_OPEN_WIDTH_MM = 20.0  # 접근할 때 그리퍼 폭 (사용자 지정 15 → 20mm)
CAP_PICK_PUSH_FORCE_N = 0.4  # 잡기 전에 커버까지 밀 때 반대쪽 힘 (cap_store 는 CAP_STORE_PUSH_FORCE_N, 사용자 요청 0.35 → 0.4)
CAP_PICK_GRIP_FORCE_N = 20.0  # TODO: 확정 필요. 통신 명령으로 잡는 힘 (놓을 때와 같은 값을 임시로 씀)
CAP_PICK_GRIP_DRIFT_MM = 10.0  # TODO: 확정 필요. 순응 제어로 잡은 뒤 티칭 자세에서 벗어나도 되는 거리
CAP_PICK_TOUCH_RETRIES = 4  # 커버에 안 닿았을 때 다시 재고 접근하는 횟수 (처음 1회 + 재시도 4회)
# cap_close (쥔 캡을 열린 주유구 fuel_inlet 에 대고 돌려 잠그기). 로봇에서 안 돌려 봄
CAP_CLOSE_MID_MM = 70.0  # TODO: 확정 필요. 입구 앞 이 거리(캡 끝 기준)에서 기울기를 맞추고 다시 본다
CAP_CLOSE_APPROACH_MM = 20.0  # TODO: 확정 필요. 입구 앞 이 거리까지 직선으로 다가간다
CAP_CLOSE_PAST_MM = 15.0  # TODO: 확정 필요. 입구 면을 지나 접촉을 찾는 최대 거리
# 잰 입구 중심에 더하는 실측 보정 (베이스 x, y, z mm). 2026-12-03: 20mm 앞에서 캡이 입구 중심보다 약 3mm 높았다
CAP_CLOSE_TRIM_MM = (-4.8, 5.7, -13.9)  # 2026-12-03 손으로 맞춘 자세 - 잰 입구 중심 (옆 방향, 베이스). 입구 측정이 위로 치우침
# cap_pick 은 손잡이 가운데가 아니라 위에서 3번째 칸(2026-12-03 사진)을 잡는다 → 캡 축이 TCP 축에서 옆으로 벗어나 있다.
# 손잡이(바)는 손가락이 닫히는 방향(TCP x, GRIPPER_FINGER_AXIS_DEG 0°)에 수직인 TCP y 를 따라 놓인다.
# 잡은 점에서 캡 중심까지 TCP y 거리(mm, 부호 포함). cap_close 는 이 점을 TCP 로 등록해 겨냥·회전 중심으로 쓴다.
# 2026-12-03 실측: 캡 중심이 잡은 점보다 1cm 아래. 그때 TCP y 가 베이스 +z(0.94) 쪽이라 TCP -y 10mm.
# None 이면 cap_close 를 실행하지 않는다.
CAP_CLOSE_GRIP_FROM_CENTER_MM = -10.0  # -19 로 바꿨더니 더 위로 벗어나 되돌림 (2026-12-03)
# 입구 앞 CAP_CLOSE_APPROACH_MM 에 도착한 뒤 베이스 -z 로 이만큼 더 내린다 (2026-12-03 사용자 요청: 정중앙보다 위라서 5mm)
CAP_CLOSE_FINAL_DROP_MM = 0.0  # 위 실측 보정에 포함
# 돌려 잠글 때 순응 제어 상태에서 툴 +z 로 이만큼 더 밀어 약하게 누르며 돈다 (나사산이 물리게).
# 순응 강성(CAP_COMPLIANCE_STIFFNESS z 1500N/m)이면 1mm 당 약 1.5N → 2mm 는 약 3N. TODO: 결과 보고 조정
CAP_CLOSE_TURN_PRESS_MM = 2.0
CAP_CLOSE_PUSH_MAX_MM = 45.0
# cap_close_push: CAP_CONTACT_FORCE_N 을 감지한 뒤 순응 제어 그대로 툴 +z 로 이만큼 더 민다 (사용자 요청 4mm)
CAP_CLOSE_EXTRA_PUSH_MM = 4.0  # cap_close_push 가 들어갈 최대 거리 (사용자 요청 35 → 45mm)
CAP_CLOSE_MAX_TILT_DEG = 30.0  # COVER_START 에서 시작하면 약 20° 기울여야 한다 (2026-12-03 실측 20.1°). 20 → 30
# 접촉이 입구 면보다 이만큼 넘게 앞(캡이 아직 허공)에서 나오면 헛감지로 보고 놓지 않는다 (2026-12-03: 출발하자마자 '접촉'
# 판정 후 허공에서 돌려 캡을 떨어뜨림). TODO: 실제 접촉 거리를 보고 확정
CAP_CLOSE_EARLY_CONTACT_MM = 10.0  # 툴 z 를 입구 축에 맞추려 이보다 많이 기울여야 하면 멈춘다
CAP_CLOSE_REACH_TOLERANCE_MM = 3.0
DOT_STORE_RETREAT_MM = 60.0  # C 에서 보기 자세로 돌아가기 전에 툴 -z 로 물러나는 거리
DOT_STORE_POSE_TOLERANCE_MM = 3.0
DOT_STORE_POSE_TOLERANCE_DEG = 2.0


# --- 주유건 잡기·넣기·거치대 꽂기 (원본 wrist_nozzle_flow.py = wrist_nozzle_pick.py + wrist_nozzle_insert.py
#     + wrist_nozzle_place.py, 2026-12-03 nozzle_flow_1203.zip). 좌표·값·단계 순서는 원본 그대로 옮겼다. 로봇에서 안 돌려 봄 ---
# 원본에서 s 를 한 번 누르는 것 = 아래 부분 동작 하나 (robot_control r 메뉴에서 이름으로 실행):
#   pump_pick  = 잡기 1~5: pump_pick_ready → pump_pick_look → pump_pick_refine → pump_pick_grip → pump_pick_lift
#                + 넣기 1: pump_pick_tcp (잡았는지 폭으로 확인 → TCP Pump + 툴 Pump_weight. 원본 흐름에서 들어 올린 뒤
#                  바로 하던 것. 넣기 0단계는 그 자리면 건너뛰므로 순서는 같다)
#   pump_fuel  = 넣기 0, 2~5: pump_fuel_return → pump_fuel_start → pump_fuel_mid → pump_fuel_approach → pump_fuel_insert
#   (주유: 노즐이 꽂힌 채로)
#   pump_store = 넣기 6~7: pump_withdraw, 꽂기 1~7: pump_store_check → pump_store_go → pump_store_down
#                → pump_store_release → pump_store_up → pump_store_home, 끝으로 (확인 없이) 그리퍼 TCP 로
# 원본에서 사람이 화면 메시지를 보고 멈추던 경우(못 찾음, 걸림, 힘 과다 등)는 RuntimeError 로 멈춘다.
# 카메라 좌표는 원본 보정(T_gripper2camera.npy, 그리퍼 TCP 240mm 기준)을 쓴다: app/robot/config/nozzle_T_gripper2camera.npy
#   (다른 동작이 쓰는 camera_hand_eye.yaml 과는 카메라 위치가 툴 z 로 약 17mm, 툴 z 축 회전이 약 3° 다르다)
NOZZLE_CAMERA_FILE = 'nozzle_T_gripper2camera.npy'
NOZZLE_CAMERA_TCP_Z_MM = 240.0  # 위 보정의 기준 TCP (GripperDA_v1). Pump TCP 일 때 원본의 'T_g2c z -60mm' 와 같은 계산
NOZZLE_POSE_DIR = Path.home() / '.ros' / 'robo_shot_nozzle'  # 원본 ~/FUEL_ON_dataset/robot
NOZZLE_GRASP_POSE_FILE = NOZZLE_POSE_DIR / 'grasp_pose.json'  # 잡은 순간(grasp) + 들어 올린 뒤(lift) 자세. 꽂기가 읽는다
NOZZLE_GRASP_END_FILE = NOZZLE_POSE_DIR / 'grasp_end_pose.json'  # 들어 올린 자세 관절만 (넣기 0단계가 읽는다)
NOZZLE_SAM_FILE = 'sam2.1_t.pt'  # app/wrist/models 에 있으면 쓴다 (원본 ~/FUEL_ON_dataset/sam2.1_t.pt). 없으면 원본처럼 YOLO 박스 기준
NOZZLE_CONF, NOZZLE_FRAMES = 0.4, 5
NOZZLE_PICK_GRIP_CONF = 0.25  # 잡기의 손잡이(nozzle_grip) 전용 신뢰도 (2026-12-04 사용자 요청, 0.4 → 0.2 → 0.25). 낮을수록 잘 잡히지만 오검출이 늘 수 있다
NOZZLE_GRIPPER_FORCE_N = 40.0  # 원본 RG.move_gripper / close_gripper 기본 힘 400 (0.1N 단위)
NOZZLE_HOME_J = [0, 0, 90, 0, 90, 0]  # 원본 JREADY / HOME_J
NOZZLE_TOOL_NAME = 'Pump_weight'  # 펜던트에 등록된 주유건 무게 (1.45kg)
NOZZLE_MAX_JUMP_MM = 300.0
# 잡기 (wrist_nozzle_pick.py)
NOZZLE_PICK_GRASP_EXAMPLE = [270.07, 251.64, 184.23, 120.87, 179.97, 120.78]  # 펜던트 예시 잡기 자세 (BASE, 그리퍼 TCP)
NOZZLE_PICK_LOOK_UP = 100.0  # 보는 자세 = 예시 잡기 자세 + 이 높이 (mm). 들어 올리는 높이도 같다
NOZZLE_PICK_VELOCITY, NOZZLE_PICK_ACCELERATION = 67.5, 67.5  # 2026-12-03 사용자 요청: 30 → 45 → 67.5 (+50% 두 번)
NOZZLE_PICK_SLOW_VELOCITY, NOZZLE_PICK_SLOW_ACCELERATION = 18.0, 18.0  # 2026-12-03 사용자 요청: 8 → 12 → 18 (+50% 두 번)
NOZZLE_PICK_APPROACH_MM = 30.0  # 잡기 높이 위 이만큼에서 한 번 멈춰 다시 본다
NOZZLE_PICK_FAR_LIMIT_MM = 200.0  # 손잡이가 예시 위치와 이 이상 다르면 진행 안 함
NOZZLE_PICK_NEAR_FIX_MAX_MM = 15.0  # 3cm 위 재보정 최대
NOZZLE_PICK_TIP_SHORT_MM = 20.0  # 실제 손끝이 TCP(240mm) 보다 짧은 거리
NOZZLE_PICK_GRIP_DEPTH_MM = 65.0  # 손끝을 손잡이 윗면보다 이만큼 아래에 둔다
NOZZLE_PICK_GRASP_DX_MM = 0.0  # 손잡이 중심에서 base X 로 더 가는 거리 (화면 오른쪽 = +X)
NOZZLE_PICK_GRASP_DY_MM = -10.0  # 같은 방식으로 base Y (화면 아래쪽 = -Y)
NOZZLE_PICK_Z_MIN_MM = 60.0  # 잡기 TCP Z 하한
NOZZLE_PICK_GRASP_Z_TCP = None  # 숫자를 넣으면 depth 대신 이 TCP 높이로 잡는다
NOZZLE_PICK_HEIGHT_TOL_MM = 15.0  # 보는 높이와 3cm 위에서 잰 손잡이 높이가 이 이상 다르면 멈춤
NOZZLE_PICK_OPEN_MM = 35.0  # 잡기 전에 그리퍼를 이만큼만 연다
# 닫은 뒤 폭이 이보다 크면 잡음. 원본 get_width = 레지스터 267 = RG2State.width_without_offset_mm (빈손으로 닫으면 10.5mm)
NOZZLE_PICK_HOLD_MIN_MM = 13.5
NOZZLE_PICK_DRY_RUN = False  # True 면 3단계 뒤 잡지 않고 들어 올린다
# 넣기 (wrist_nozzle_insert.py)
NOZZLE_GRASP_END_J = [36.2, 4.5, 59.8, 5.5, 115.1, 38.6]  # 잡고 들어 올린 마지막 자세 (파일이 없을 때)
NOZZLE_GRASP_FAR_DEG = 40.0  # TCP 전환 때 입구 시작 자세 후보에서 이만큼 넘게 멀면 '잡은 마지막 자세'로 기록
NOZZLE_START_VELOCITY = 15.0  # 시작 자세 관절 이동 속도 (START_MODE = "joint", 후보는 poses.PUMP_START_J_CANDIDATES)
NOZZLE_AUTO_ALIGN = True
NOZZLE_RELOCATE_AT_APPROACH = True  # 4단계(입구 앞 4cm)에서도 입구를 다시 잡아 보정
NOZZLE_ALIGN_MODE = 'image'  # 'image': 노즐 끝이 입구 중심의 화면 위치에 오도록 / 'axis': 도구 축이 입구 중심을 지나도록
NOZZLE_ALIGN_TOL_PX = 4.0
NOZZLE_ALIGN_TOL_MM = 1.5
NOZZLE_ALIGN_GAIN = 1.0
NOZZLE_ALIGN_STEP_MM = 40.0
NOZZLE_ALIGN_MAX_MM = 100.0
NOZZLE_ALIGN_ITER = 3
NOZZLE_ALIGN_SETTLE_S = 0.4
NOZZLE_USE_SAM = True
NOZZLE_DEFAULT_NUDGE = 'jj'  # 입구를 잡으면 목표를 카메라 기준 왼쪽으로 NOZZLE_NUDGE_MM x 2 옮겨 둔다
NOZZLE_TIP_LOCK = True
NOZZLE_TIP_LOCK_N = 8
NOZZLE_TIP_LOCK_SPREAD_PX = 6.0
NOZZLE_TIP_JUMP_PX = 15.0
NOZZLE_NUDGE_MM = 2.0
NOZZLE_MIN_Z_MM = 70.0  # 이동 목표 TCP(주유건 끝) z 가 이보다 낮으면 움직이지 않는다
NOZZLE_VELOCITY, NOZZLE_ACCELERATION = 30.0, 30.0
NOZZLE_SLOW_VELOCITY, NOZZLE_SLOW_ACCELERATION = 8.0, 8.0
NOZZLE_MID_MM = 70.0  # 입구 앞 이 거리에서 다시 인식
NOZZLE_APPROACH_MM = 40.0  # 입구 앞 이 거리까지 접근
NOZZLE_PUSH_VELOCITY, NOZZLE_PUSH_ACCELERATION = 10.0, 20.0
NOZZLE_STOP_FORCE_N = 15.0  # 밀어 넣는 방향의 힘 변화가 이 이상이면 멈춤
NOZZLE_SETTLE_MM = 8.0  # 출발 직후 이 거리까지는 판정 안 함
NOZZLE_TARE_S = 0.4  # 그 뒤 이 시간 동안의 힘을 새 영점으로
NOZZLE_CONFIRM_S = 0.05
NOZZLE_FORCE_WINDOW = 15  # 중앙값 필터 길이 (원본 값)
NOZZLE_MIN_INSERT_MM = 15.0  # 이보다 덜 들어가고 힘이 오르면 '걸림'
NOZZLE_INSERT_MAX_MM = 150.0
NOZZLE_ABORT_FORCE_N = 30.0
NOZZLE_MAX_REFINE_MM = 15.0  # 다시 본 입구 위치가 이보다 다르면 처음 값을 쓴다 (cap_close 도 쓴다)
NOZZLE_PLANE_MAX_RESIDUAL_MM = 5.0
NOZZLE_TILT_WARN_DEG = 10.0
NOZZLE_RETREAT_MM = 150.0  # 잡은 자세로 돌기 전에 입구 반대쪽으로 곧게 빠지는 거리
NOZZLE_RETREAT_VELOCITY, NOZZLE_RETREAT_ACCELERATION = 30.0, 30.0
NOZZLE_DOWN_VELOCITY, NOZZLE_DOWN_ACCELERATION = 30.0, 30.0
NOZZLE_VIA_APPROACH = True  # 시작 자세로 갈 때 입구 뒤·위 경유점으로 관절 이동한 뒤 직선으로
NOZZLE_RISE_MM = 100.0
NOZZLE_RISE_MAX_Z_MM = 450.0
NOZZLE_GRASP_NEAR_DEG = 8.0  # 관절 변화 합이 이보다 작으면 이미 도착
NOZZLE_DRY_RUN = False  # True 면 4단계(입구 앞 4cm)에서 멈춘다
# 거치대 꽂기 (wrist_nozzle_place.py)
NOZZLE_PLACE_DESCEND_MM = 100.0  # 잡기 기록이 없을 때 수직으로 내려가는 거리
NOZZLE_PLACE_USE_FORCE = False  # False: 힘 감지 없이 들어 올린 만큼 내려감 (마지막 SLOW_ZONE 만 천천히)
NOZZLE_PLACE_SLOW_ZONE_MM = 30.0
NOZZLE_PLACE_FAST_VELOCITY, NOZZLE_PLACE_FAST_ACCELERATION = 20.0, 20.0
NOZZLE_PLACE_SLOW_VELOCITY, NOZZLE_PLACE_SLOW_ACCELERATION = 8.0, 15.0
NOZZLE_PLACE_SEAT_FORCE_N = 10.0
NOZZLE_PLACE_OPEN_MM = 35.0
NOZZLE_PLACE_LIFT_MM = 100.0
NOZZLE_PLACE_MIN_Z_MM = 60.0
NOZZLE_PLACE_JOINT_NEAR_DEG = 2.0  # 잡은 마지막 자세와 관절 최대 차가 이 이하면 이동 안 함
NOZZLE_PLACE_HOME_VELOCITY = 20.0
NOZZLE_PLACE_DRY_RUN = False  # True 면 1차 내려가기 뒤 멈춘다


# --- TCP 자동 전환 ---
# 저장된 자세(COVER_START 등)는 GRIPPER_TCP 기준이다. TCP 가 풀린 채(컨트롤러 리셋 등) 이동하면 플랜지가 그 자리로 가서 충돌한다.
# 규칙:
#   그리퍼 단계(cover_open, cap_open, cap_store, pump_pick 시작, cap_pick, cap_close, cover_close)는 GRIPPER_TCP 로 자동 전환.
#     단 지금 PUMP_TCP 면 펌프를 쥐고 있을 수 있으니 바꾸지 않고 멈춘다 (PUMP → GRIPPER 는 pump_store 끝에서만).
#   pump_pick: 들어 올린 뒤 그리퍼 폭이 NOZZLE_PICK_HOLD_MIN_MM 보다 클 때만(원본 판정) PUMP_TCP + Pump_weight 로 바꾼다.
#   pump_fuel: PUMP_TCP 여야 한다 (아니면 멈춤. 자동으로 바꾸지 않음).
#   pump_store: PUMP_TCP 로 시작 → 펌프를 놓고(그리퍼 열기) 홈으로 간 뒤 확인 없이 GRIPPER_TCP 로 바꾼다.
GRIPPER_TCP = 'GripperDA_v1'
PUMP_TCP = 'Pump'
# 캡을 쥐었을 때의 TCP: 그리퍼 TCP(플랜지 z 240mm, 실측: 플랜지·TCP 위치 차이)에서 툴 z 로 25mm 더 나간 쥔 캡 끝.
# 컨트롤러에 없으면 처음 고를 때 이 값으로 등록한다.
CAP_TCP = 'GripperCap'
GRIPPER_TCP_Z_MM = 240.0
CAP_TCP_EXTRA_Z_MM = 25.0
CAP_TCP_OFFSET = (0.0, 0.0, GRIPPER_TCP_Z_MM + CAP_TCP_EXTRA_Z_MM, 0.0, 0.0, 0.0)
# 손목 특이점(J5 ≈ 0°) 근처에서는 제어기가 툴 힘을 0 으로 보낼 수 있다 (2026-12-02 실측: J5 2.9° 에서 6축 모두 0).
FORCE_BASELINE_SAMPLES = 10  # 접촉 기준 Fz 를 잡을 때 평균낼 샘플 수
FORCE_SAMPLE_INTERVAL = 0.05  # 힘 읽기 간격(s)
# move_tool_watching_force 출발 구간: 토크로 추정한 힘이 움직이기 시작할 때 이동 반대로 튄다 (2026-12-03 실측 허공에서 6.1N).
WATCH_SETTLE_MM = 8.0  # 이만큼 가거나 가속 시간(속도/가속도) + WATCH_SETTLE_EXTRA_S 가 지나면 출발 구간 끝 (먼저 오는 쪽)
WATCH_SETTLE_EXTRA_S = 0.2
WATCH_TARE_S = 0.2  # 그 뒤 이 시간 동안의 힘 평균을 새 기준으로
WATCH_HARD_FORCE_N = 10.0  # 출발 구간을 포함해 언제나: 출발 전 힘 대비 이 이상이면 바로 멈춘다



# 힘을 보며 움직이는 구간의 측정값을 모두 남긴다 (감지 힘을 정할 근거). 날짜별 CSV, None 이면 남기지 않는다.
FORCE_LOG_DIR = Path.home() / '.ros' / 'robo_shot_force'
FORCE_LOG_FIELDS = ('time', 'run', 'step', 'elapsed_s', 'fx', 'fy', 'fz', 'base_fx', 'base_fy', 'base_fz',
                    'change_n', 'limit_n', 'move', 'outcome')


ZERO_FORCE_EPS = 0.01  # 6축 힘·토크가 모두 이보다 작으면 값이 안 오는 것으로 본다 (N, Nm)


class ZeroForceError(RuntimeError):
    """The tool force reads exactly zero on all axes (no force signal)."""


class ForceLog:
    """Collect the force samples of one watched move and append them to the daily CSV when it ends."""

    def __init__(self, step: str, baseline, limit_n: float, move) -> None:
        self.step, self.baseline, self.limit_n = step, [float(v) for v in baseline[:3]], limit_n
        self.move = ' '.join(f'{v:.1f}' for v in move)
        self.run = datetime.now().strftime('%H%M%S.%f')[:-3]  # 한 번의 이동을 묶는 값
        self.started = time.monotonic()
        self.samples = []  # (시각, 경과, 힘 xyz, 기준 대비 변화 N)

    def add(self, force, change: float) -> None:
        self.samples.append((datetime.now().isoformat(timespec='milliseconds'), time.monotonic() - self.started,
                             [float(v) for v in force[:3]], float(change)))

    def close(self, outcome: str) -> None:
        """Print a one-line summary and write the samples. Logging problems never stop the robot code."""
        if not self.samples:
            return
        peak = max(sample[3] for sample in self.samples)
        print(f'Force [{self.step}]: {len(self.samples)} samples, max change {peak:.2f} N '
              f'(limit {self.limit_n:g} N), {outcome}', flush=True)
        if FORCE_LOG_DIR is None:
            return
        try:
            FORCE_LOG_DIR.mkdir(parents=True, exist_ok=True)
            path = FORCE_LOG_DIR / f'{datetime.now():%Y-%m-%d}.csv'
            new = not path.exists()
            with path.open('a', newline='') as handle:
                writer = csv.writer(handle)
                if new:
                    writer.writerow(FORCE_LOG_FIELDS)
                for stamp, elapsed, force, change in self.samples:
                    writer.writerow([stamp, self.run, self.step, f'{elapsed:.3f}', *(f'{v:.3f}' for v in force),
                                     *(f'{v:.3f}' for v in self.baseline), f'{change:.3f}', f'{self.limit_n:g}',
                                     self.move, outcome])
        except OSError as error:
            print(f'Could not write the force log: {error}', flush=True)


def load_nozzle_camera() -> np.ndarray:
    """The original wrist camera calibration (T_gripper2camera.npy, gripper TCP 240 mm -> camera, mm)."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / 'app' / 'robot' / 'config' / NOZZLE_CAMERA_FILE
        if candidate.is_file():
            return np.load(candidate)
    raise NotImplementedError(f'Camera calibration {NOZZLE_CAMERA_FILE} not found in app/robot/config.')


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
        # cover_open 이 성공해 끝난 관절값. cap_open 이 이 자리에서 바로 시작할지 판단한다 (CAP_OPEN_FROM_COVER_END)
        self.cover_open_end_joints = None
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

    def get_tool_force(self, reference=None):
        """Read the six-axis force and torque in the tool frame, or in reference when given."""
        # 활성 툴 좌표계 기준 6축 힘과 토크를 읽습니다.
        from DSR_ROBOT2 import get_tool_force

        result = get_tool_force(ref=self._tool_reference if reference is None else reference)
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
        if max(abs(v) for v in values) < ZERO_FORCE_EPS:
            # 실물 센서는 닿지 않아도 흔들린다 (노이즈 0.2~1.3N). 6축이 모두 0 근처면 값이 안 오는 것 → 힘을 믿고 밀면 안 된다.
            # 손목 특이점에서는 정확한 0 이 아니라 -0.000 같은 아주 작은 값도 온다 (2026-12-03 실측: J5 1° 아래)
            raise ZeroForceError('The tool force reads exactly zero on all axes; force sensing is not working. '
                               'Not moving on force.')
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
                f'Active TCP is {PUMP_TCP!r}: the pump may still be held. Run pump_store first '
                f'(it switches back to {GRIPPER_TCP!r} after releasing the pump), or select the TCP manually.'
            )
        print(f'Active TCP is {current or "(not selected)"}; selecting {GRIPPER_TCP!r}.', flush=True)
        self.set_tcp(GRIPPER_TCP)

    def select_cap_tcp(self) -> None:
        """Select CAP_TCP (the held cap's end), registering it on the controller first if needed."""
        # 캡을 쥔 뒤: TCP 를 그리퍼 TCP 보다 툴 z 로 CAP_TCP_EXTRA_Z_MM 앞(쥔 캡 끝)으로 바꾼다.
        if self.get_current_tcp_name() == CAP_TCP:
            return
        try:
            self.set_tcp(CAP_TCP)
        except RuntimeError as error:
            print(f'Selecting {CAP_TCP!r} failed ({error}); registering it as {list(CAP_TCP_OFFSET)}.', flush=True)
            self.register_tcp(CAP_TCP, CAP_TCP_OFFSET)
            self.set_tcp(CAP_TCP)
        print(f'Cap held; TCP switched to {CAP_TCP!r} (gripper TCP + tool z {CAP_TCP_EXTRA_Z_MM:g} mm).', flush=True)

    def register_tcp(self, name: str, offset) -> None:
        """Register a TCP on the controller (only accepted in manual mode), restoring the prior mode."""
        # 컨트롤러는 자동 모드에서 TCP 등록(config_create_tcp)을 거절한다 (2026-12-02 실측: success=False).
        # 수동 모드로 바꿔 등록하고 원래 모드로 되돌린다.
        from DSR_ROBOT2 import add_tcp

        original_mode = self._get_robot_mode()
        restore_autonomous_mode = original_mode == self._autonomous_mode
        try:
            if restore_autonomous_mode:
                self.set_manual_mode()
            if add_tcp(name, list(offset)) != 0:
                raise RuntimeError(f'Registering TCP {name!r} {list(offset)} failed.')
        finally:
            if restore_autonomous_mode:
                self.set_autonomous_mode()
        if self._get_robot_mode() != original_mode:
            raise RuntimeError(f'TCP {name!r} registered, but the robot mode {original_mode} was not restored.')

    def select_cap_close_tcp(self) -> None:
        """Select a TCP at the held cap's axis (end of the cap), registering it first if needed."""
        # 이름에 오프셋을 넣어, 값을 바꾸면 새 TCP 로 등록되게 한다 (예전 값으로 등록된 TCP 를 잘못 쓰지 않게)
        offset_y = CAP_CLOSE_GRIP_FROM_CENTER_MM
        if offset_y is None:
            raise NotImplementedError(
                'CAP_CLOSE_GRIP_FROM_CENTER_MM is not set: measure how far (TCP y, mm) the cap center is from the '
                'point cap_pick grips on the handle.')
        name = f'CapClose_Y{round(offset_y * 10):+d}'
        offset = (0.0, float(offset_y), GRIPPER_TCP_Z_MM + CAP_TCP_EXTRA_Z_MM, 0.0, 0.0, 0.0)
        current = self.get_current_tcp_name()
        if current == name:
            return
        if current == PUMP_TCP:
            raise RuntimeError(f'Active TCP is {PUMP_TCP!r}: the pump may still be held. Not closing the cap.')
        try:
            self.set_tcp(name)
        except RuntimeError as error:
            print(f'Selecting {name!r} failed ({error}); registering it as {list(offset)}.', flush=True)
            self.register_tcp(name, offset)
            self.set_tcp(name)
        print(f'TCP switched to {name!r}: the held cap\'s axis ({offset_y:+g} mm along TCP y from the grip).',
              flush=True)

    def ensure_cap_tcp(self) -> None:
        """Make CAP_TCP active for carrying the cap (never leaving PUMP_TCP)."""
        current = self.get_current_tcp_name()
        if current == CAP_TCP:
            return
        if current == PUMP_TCP:
            raise RuntimeError(f'Active TCP is {PUMP_TCP!r}: the pump may still be held. Not carrying the cap.')
        self.select_cap_tcp()

    def tcp_pose(self, gripper_pose):
        """Convert a pose saved for GRIPPER_TCP into the same flange pose for the active TCP."""
        # 저장된 자세는 그리퍼 TCP 기준. CAP_TCP 면 같은 플랜지 자세가 되도록 툴 z 로 CAP_TCP_EXTRA_Z_MM 앞 점을 준다.
        pose = list(gripper_pose)
        if self.get_current_tcp_name() != CAP_TCP:
            return pose
        from robo_shot_bridge import cap_vision as cv

        m = cv.zyz_pose_to_matrix(pose)
        return list(m[:3, 3] + m[:3, 2] * CAP_TCP_EXTRA_Z_MM) + pose[3:6]

    def require_pump_tcp(self) -> None:
        """Raise unless PUMP_TCP is active (it is only selected after pump_pick confirms the grip)."""
        current = self.get_current_tcp_name()
        if current != PUMP_TCP:
            raise RuntimeError(
                f'Active TCP is {current or "(not selected)"}, not {PUMP_TCP!r}. '
                f'{PUMP_TCP!r} is selected only after pump_pick confirms the pump is gripped.'
            )

    def switch_to_pump_tcp_after_grip(self) -> None:
        """Select PUMP_TCP and the pump weight only if the RG2 width shows the pump is held (original pick check)."""
        # pump_pick 마지막 (원본 넣기 1단계): 그리퍼 폭이 NOZZLE_PICK_HOLD_MIN_MM 보다 크면(손잡이를 물고 있음) TCP 를
        # Pump(300mm), 툴을 Pump_weight 로 바꾼다. 원본 wc.switch_tcp 처럼 자동 모드에서는 수동 모드를 거친다.
        width = self.nozzle_gripper_width()
        if width is None or width <= NOZZLE_PICK_HOLD_MIN_MM:
            raise RuntimeError(
                f'Pump not gripped (width {"unreadable" if width is None else format(width, ".1f") + " mm"}; need more '
                f'than {NOZZLE_PICK_HOLD_MIN_MM:g} mm). Keeping TCP {GRIPPER_TCP!r}.'
            )
        current_tool = self.get_current_tool_name()
        if current_tool != NOZZLE_TOOL_NAME:
            self.tool_before_pump = current_tool
        self.set_tcp(PUMP_TCP)
        self.select_tool_profile(NOZZLE_TOOL_NAME)
        print(f'Pump gripped (width {width:.1f} mm); TCP {PUMP_TCP!r}, tool {NOZZLE_TOOL_NAME!r}.', flush=True)

    def switch_to_gripper_tcp_after_release(self) -> None:
        """Select GRIPPER_TCP after the pump was let go (no RG2 release check)."""
        # pump_store 마지막: 그리퍼를 열어 펌프를 놓았으므로 확인 없이 TCP 를 그리퍼로 바꿉니다.
        # (홈 가기 전에 그리퍼를 끝까지 닫아서, 빈 손이어도 RG2 grip detected 가 켜져 확인이 항상 실패했다. 2026-12-03)
        self.set_tcp(GRIPPER_TCP)
        print(f'Pump released; TCP switched to {GRIPPER_TCP!r} (no release check).', flush=True)
        if getattr(self, 'tool_before_pump', None):
            self.select_tool_profile(self.tool_before_pump)  # 주유건 무게 설정을 되돌린다
            self.tool_before_pump = None

    def select_tool_profile(self, name: str) -> None:
        """Select a Tool (weight) profile, going through manual mode like set_tcp (autonomous mode rejects set_tool)."""
        if self.get_current_tool_name() == name:
            return
        original_mode = self._get_robot_mode()
        restore_autonomous_mode = original_mode == self._autonomous_mode
        try:
            if restore_autonomous_mode:
                self.set_manual_mode()
            self.set_tool(name)
        finally:
            if restore_autonomous_mode:
                self.set_autonomous_mode()
        if self._get_robot_mode() != original_mode:
            raise RuntimeError(f'Tool {name!r} selected, but the robot mode {original_mode} was not restored.')

    def force_grip_closed(self) -> None:
        """Close the RG2 to 0 mm even after a partial (Modbus) opening left the outputs at 'close'."""
        # 부분 열기(rg2.move) 뒤에는 디지털 출력이 '닫힘' 그대로라 grip_close 만으로는 안 움직인다 → 폭 0 명령도 보낸다
        self.grip_close()
        self.rg2.move(0.0, DOT_STORE_RELEASE_FORCE_N)
        self._wait(0.5)  # busy 가 켜지기 전에 읽지 않게
        _, state = self.check_grip(0.0)
        print(f'Gripper close check: {state.describe()}', flush=True)
        if state.safety_error or state.busy or state.width_mm > COVER_CLOSED_MAX_WIDTH_MM:
            raise RuntimeError(f'The gripper did not close ({state.describe()}); not moving.')

    def cover_open(self) -> None:
        """Open the fuel-door cover by pressing its push point with the gripper tip until a target force."""
        # 주유구 커버를 엽니다 (wrist_cover_open.py 이식). 단계는 위 COVER_* 상수 설명 참고.
        if self.cap_vision is None:
            raise NotImplementedError('Cover vision is not connected (cap_vision is None).')
        self.cover_open_end_joints = None
        self.ensure_gripper_tcp()
        # 그리퍼를 닫고 준비 자세(HOME)를 거쳐 COVER_START 로 간다 (원본 1·2단계).
        self.force_grip_closed()
        self._wait(1.0)
        self.move_joints(list(poses.HOME), COVER_VELOCITY * COVER_OPEN_SPEED_SCALE, COVER_ACCELERATION * COVER_OPEN_SPEED_SCALE)
        self.move_task_position(list(poses.COVER_START), COVER_VELOCITY * COVER_OPEN_SPEED_SCALE, COVER_ACCELERATION * COVER_OPEN_SPEED_SCALE)

        target = self.locate_cover_push_point()
        try:
            current = self.get_current_cartesian_position()
            orientation = list(current[3:6])
            normal = target['normal']
            tool_z = self.tool_z_axis(current)
            down = np.array([0.0, 0.0, -1.0]) - np.dot([0.0, 0.0, -1.0], normal) * normal  # 커버 면을 따라 '아래'
            down /= np.linalg.norm(down)
            horizontal = np.array([normal[0], normal[1], 0.0])
            horizontal /= np.linalg.norm(horizontal)
            approach = (1.0 - COVER_LEVEL) * normal + COVER_LEVEL * horizontal  # 접근 방향 (로봇 쪽)
            approach /= np.linalg.norm(approach)
            print(f'Cover approach direction {np.round(approach, 2)} '
                  f'(angle from above {math.degrees(math.asin(approach[2])):.0f} deg)', flush=True)
            point = target['point']
            self.mark_target(point, 'push')

            def at(distance):
                return self.cover_press_pose(point, down, approach, tool_z, orientation, distance)

            if COVER_MID_MM > COVER_APPROACH_MM:
                self.move_to_pose_by_joints(at(COVER_MID_MM), self.get_current_joint_positions(),
                                            COVER_OPEN_SPEED_SCALE)
                again = self.locate_cover_push_point(required=False)
                if again is not None:
                    print(f'Corrected the push point by {np.round(again["point"] - point, 1)} mm.', flush=True)
                    point = again['point']
                    self.mark_target(point, 'push')
            self.move_task_position(at(COVER_APPROACH_MM), COVER_VELOCITY * COVER_OPEN_SPEED_SCALE, COVER_ACCELERATION * COVER_OPEN_SPEED_SCALE)
            result, force = self.press_cover(at)
            self.move_task_position(at(COVER_APPROACH_MM), COVER_PUSH_VELOCITY * COVER_OPEN_SPEED_SCALE,
                                    COVER_PUSH_ACCELERATION * COVER_OPEN_SPEED_SCALE)
            if COVER_MID_MM > COVER_APPROACH_MM:
                self.move_task_position(at(COVER_MID_MM), COVER_VELOCITY * COVER_OPEN_SPEED_SCALE, COVER_ACCELERATION * COVER_OPEN_SPEED_SCALE)
            # COVER_START 로 돌아가지 않고 누르는 곳 앞 COVER_MID_MM 에서 끝낸다. 이어지는 cap_open 은 이 자리에서 시작한다 (사용자 요청)
            if result == 'overforce':
                raise RuntimeError(f'Cover push force too high ({force:.0f} N > {COVER_ABORT_N:g}); backed off.')
            if result == 'limit':
                raise RuntimeError(
                    f'Reached {COVER_MAX_EXTRA_MM:g} mm past the surface with only {force:.1f} N '
                    f'(target {COVER_PRESS_TARGET_N:g}); check the push point position.')
        finally:
            self.clear_markers()
        self._wait(COVER_SETTLE_TIME)
        view = self.cap_vision.measure_cover_3d()
        print(f'Cover check: closed {view.closed}/{view.frames}, open {view.opened}/{view.frames}', flush=True)
        if view.opened <= view.closed:
            raise RuntimeError(f'The cover still looks closed (open {view.opened}, closed {view.closed}).')
        self.cover_open_end_joints = list(self.get_current_joint_positions())

    @staticmethod
    def tool_z_axis(pose) -> np.ndarray:
        """The tool z axis (base frame) of a pose."""
        from robo_shot_bridge import cap_vision as cv

        return cv.zyz_pose_to_matrix(pose)[:3, 2]

    @staticmethod
    def cover_press_pose(point, down, approach, tool_z, orientation, distance):
        """TCP pose whose real fingertip is `distance` mm in front of the push point (negative = inside the cover)."""
        # 실제 손끝 = TCP - COVER_TIP_SHORT_MM·툴z (TCP 가 손끝보다 앞에 잡혀 있음) → TCP = 목표 + COVER_TIP_SHORT_MM·툴z.
        # 누르는 곳에서 커버 면을 따라 COVER_DOWN_MM 아래 점을 누른다.
        goal = np.asarray(point) + np.asarray(down) * COVER_DOWN_MM + np.asarray(approach) * distance
        tcp = goal + np.asarray(tool_z) * COVER_TIP_SHORT_MM
        return [float(v) for v in tcp] + [float(v) for v in orientation]

    def locate_cover_push_point(self, required: bool = True):
        """Look at the closed cover: return {'point': push point (base mm), 'normal': cover normal (base)}.

        With required=False a failed look returns None instead of raising.
        """
        # 닫힌 커버가 보이고 누르는 곳을 찾으면 깊이로 3D 점(베이스 좌표)을 구한다. 커버 평면 법선은 필수(required)일 때만 본다.
        from robo_shot_bridge import cap_vision as cv

        def fail(message):
            if required:
                raise RuntimeError(message)
            print(f'{message}; keeping the previous position.', flush=True)
            return None

        self._wait(COVER_SETTLE_TIME)
        view = self.cap_vision.measure_cover_3d()
        majority = (view.frames + 1) // 2
        if view.closed < majority:
            return fail(f'Closed cover not visible (closed {view.closed}/{view.frames}, open {view.opened}/{view.frames})')
        if view.push is None or view.push_frames < COVER_PUSH_MIN_FOUND:  # 누르는 곳은 한 프레임만 잡혀도 쓴다
            return fail(f'Push point not found ({view.push_frames}/{view.frames})')
        u, v, depth_mm = view.push
        fx, fy, cx, cy = self.cap_vision.intrinsics()
        camera_point = np.array([(u - cx) * depth_mm / fx, (v - cy) * depth_mm / fy, depth_mm, 1.0])
        base_to_camera = (cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
                          @ self.cap_vision.flange_to_camera_pose())
        point = (base_to_camera @ camera_point)[:3]
        print(f'Push point pixel ({u:.0f}, {v:.0f}) depth {depth_mm:.0f} mm -> base {np.round(point, 1)}', flush=True)
        current = self.get_current_cartesian_position()
        if np.linalg.norm(point - np.array(current[:3])) > COVER_MAX_DISTANCE_MM:
            return fail(f'Push point is more than {COVER_MAX_DISTANCE_MM:g} mm from the TCP')
        if not required:
            return {'point': point, 'normal': None}
        if view.normal is None:
            return fail(f'Cover plane not found (depth points {view.plane_points} < {cv.COVER_PLANE_MIN_POINTS})')
        normal = base_to_camera[:3, :3] @ view.normal
        normal /= np.linalg.norm(normal)
        angle = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(-normal, self.tool_z_axis(current)))))))
        print(f'Cover normal {np.round(normal, 2)} (plane residual {view.plane_residual_mm:.1f} mm, '
              f'{angle:.0f} deg from the tool z)', flush=True)
        if view.plane_residual_mm > COVER_PLANE_MAX_RESIDUAL_MM or angle > COVER_PLANE_MAX_ANGLE_DEG:
            return fail(f'Cover plane looks wrong (residual {view.plane_residual_mm:.1f} mm, '
                        f'{angle:.0f} deg from the tool z)')
        return {'point': point, 'normal': normal}

    def press_cover(self, at):
        """Advance 1 mm at a time from 6 mm in front, watching the force; return (result, force N).

        result: 'pressed' (reached COVER_PRESS_TARGET_N, backed off 2 mm), 'overforce' (backed off 3 mm) or 'limit'.
        """
        # 표면 6mm 앞부터 COVER_PRESS_STEP_MM 씩 전진하며 툴 힘을 본다. 거리가 아니라 힘으로 끝내므로 커버 위치·손끝 오차에 덜 민감.
        start = -6.0
        self.move_task_position(at(-start), COVER_PUSH_VELOCITY * COVER_OPEN_SPEED_SCALE,
                                    COVER_PUSH_ACCELERATION * COVER_OPEN_SPEED_SCALE)
        self._wait(COVER_SETTLE_TIME)
        # 힘은 원본(wrist_cover_open.py)처럼 베이스 좌표로 읽는다
        baseline = np.array(self.get_tool_force(self._base_reference)[:3], dtype=float)
        print(f'Cover press: baseline force {np.round(baseline, 1)} N, from {-start:g} mm in front, '
              f'{COVER_PRESS_STEP_MM:g} mm steps, target {COVER_PRESS_TARGET_N:g} N', flush=True)
        log = ForceLog('press_cover', baseline, COVER_PRESS_TARGET_N, [0.0, 0.0, COVER_MAX_EXTRA_MM])
        outcome = 'error'
        try:
            outcome, change = self._press_cover_steps(at, start, baseline, log)
            return outcome, change
        finally:
            log.close(outcome)

    def _press_cover_steps(self, at, start, baseline, log):
        """The 1 mm press loop of press_cover; every force reading goes to log."""
        depth, contact, change = start, None, 0.0
        while depth < COVER_MAX_EXTRA_MM:
            depth += COVER_PRESS_STEP_MM
            self.move_task_position(at(-depth), COVER_PUSH_VELOCITY * COVER_OPEN_SPEED_SCALE,
                                    COVER_PUSH_ACCELERATION * COVER_OPEN_SPEED_SCALE)
            self._wait(0.2)
            force = np.array(self.get_tool_force(self._base_reference)[:3], dtype=float)
            change = float(np.linalg.norm(force - baseline))
            log.add(force, change)
            print(f'  surface +{depth:.0f} mm force {change:.1f} N', flush=True)
            if change > COVER_ABORT_N:
                self.move_task_position(at(-(depth - 3.0)), COVER_PUSH_VELOCITY * COVER_OPEN_SPEED_SCALE,
                                    COVER_PUSH_ACCELERATION * COVER_OPEN_SPEED_SCALE)
                return 'overforce', change
            if contact is None and change > COVER_CONTACT_N:
                contact = depth
                print(f'  touched at surface +{depth:.0f} mm', flush=True)
            if change >= COVER_PRESS_TARGET_N:
                self.move_task_position(at(-(depth - 2.0)), COVER_PUSH_VELOCITY * COVER_OPEN_SPEED_SCALE,
                                    COVER_PUSH_ACCELERATION * COVER_OPEN_SPEED_SCALE)
                print(f'{COVER_PRESS_TARGET_N:g} N reached (surface +{depth:.0f} mm); force released.', flush=True)
                return 'pressed', change
        return 'limit', change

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

        The start of the move is not judged against force_limit: the force estimate jumps while the joints start
        to move (2026-12-03: 6.1 N against a 130 mm sideways move in mid-air, after 1.5 mm). Until WATCH_SETTLE_MM
        travelled or the acceleration time (+ WATCH_SETTLE_EXTRA_S) has passed, only WATCH_HARD_FORCE_N from rest
        stops it; then the mean force over WATCH_TARE_S becomes the reference.
        Returns True if it stopped on contact, False if the move finished.
        """
        # 툴 좌표계 상대 이동을 하면서 힘(x, y, z) 변화 크기가 force_limit 이상이면 멈춥니다.
        # 1) 출발 구간(가속): 출발 전 힘 대비 WATCH_HARD_FORCE_N 만 본다 (토크로 추정한 힘이 출발 때 이동 반대로 튄다)
        # 2) WATCH_TARE_S 동안 일정 속도로 움직일 때의 힘 평균 = 새 기준  3) 새 기준 대비 force_limit 이상이면 접촉
        from DSR_ROBOT2 import DR_STATE_IDLE

        step_name = sys._getframe(1).f_code.co_name  # 로그에 남길 호출한 동작 이름
        rest = self.read_force_baseline()
        start = None if WATCH_SETTLE_MM <= 0.0 and WATCH_TARE_S <= 0.0 else np.array(
            self.get_current_cartesian_position()[:3], dtype=float)
        settle_s = float(velocity) / max(float(acceleration), 1e-6) + WATCH_SETTLE_EXTRA_S
        self.start_tool_relative_position(increments, velocity, acceleration)
        began = time.monotonic()
        start_deadline = began + 1.0
        motion_started = False
        reference, tare, tare_since = None, [], None
        if WATCH_SETTLE_MM <= 0.0 and WATCH_TARE_S <= 0.0:
            reference = [float(v) for v in rest[:3]]  # 출발 구간 없음 = 예전처럼 출발 전 힘이 기준
        log = ForceLog(step_name, rest, force_limit, increments)
        outcome = 'error'
        try:
            while True:
                force = self.get_tool_force()
                now = time.monotonic()
                from_rest = math.dist(force[:3], rest)
                if reference is None:
                    log.add(force, from_rest)
                    if from_rest >= WATCH_HARD_FORCE_N:
                        outcome = 'contact'
                        self.stop_motion()
                        self.wait_for_motion()
                        print(f'Contact while starting: tool force changed {from_rest:.1f} N from rest '
                              f'(>= {WATCH_HARD_FORCE_N:g}; Fx/Fy/Fz {force[0]:.1f}, {force[1]:.1f}, {force[2]:.1f}).',
                              flush=True)
                        return True
                    travelled = float(np.linalg.norm(np.array(self.get_current_cartesian_position()[:3]) - start))
                    if travelled >= WATCH_SETTLE_MM or now - began >= settle_s:
                        tare_since = tare_since or now
                        tare.append(force[:3])
                        if now - tare_since >= WATCH_TARE_S:
                            reference = [float(v) for v in np.mean(np.array(tare), axis=0)]
                else:
                    change = math.dist(force[:3], reference)
                    log.add(force, change)
                    if change >= force_limit or from_rest >= WATCH_HARD_FORCE_N:
                        outcome = 'contact'
                        self.stop_motion()
                        self.wait_for_motion()
                        print(f'Contact: tool force changed {change:.1f} N from the moving reference, '
                              f'{from_rest:.1f} N from rest (Fx/Fy/Fz {force[0]:.1f}, {force[1]:.1f}, {force[2]:.1f}).',
                              flush=True)
                        return True
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    motion_started = True
                elif motion_started or time.monotonic() >= start_deadline:
                    outcome = 'finished'
                    return False
                time.sleep(FORCE_SAMPLE_INTERVAL)
        except BaseException:
            # 힘 읽기 실패 등에서도 로봇을 먼저 멈춥니다.
            self.stop_motion()
            raise
        finally:
            log.close(outcome)

    def push_until_opposing_force(self, distance, velocity, acceleration, force_limit) -> bool:
        """Push along the tool +z until the force opposing the push grows by force_limit (N).

        The reference Fz is taken while already moving (after CAP_STORE_PUSH_SETTLE_S). Until then only a hard
        collision (CAP_STORE_CONTACT_FORCE_N from rest) stops the push, and that raises. Returns True on contact.
        """
        # 툴 +z 로 밀 때 반력은 툴 -z 쪽 → 반대 방향 힘 = 기준 Fz - 지금 Fz (실측: 닿으면 이동 반대쪽으로 변함).
        from DSR_ROBOT2 import DR_STATE_IDLE

        rest = self.read_force_baseline()
        self.start_tool_relative_position([0.0, 0.0, distance, 0.0, 0.0, 0.0], velocity, acceleration)
        started = time.monotonic()
        start_deadline = started + 1.0
        motion_started = False
        samples, reference = [], None
        log = ForceLog('push_until_opposing_force', rest, force_limit, [0.0, 0.0, distance])
        outcome = 'error'
        try:
            while True:
                force = self.get_tool_force()
                elapsed = time.monotonic() - started
                if reference is None and elapsed >= CAP_STORE_PUSH_SETTLE_S + CAP_STORE_PUSH_BASELINE_S and samples:
                    reference = sum(samples) / len(samples)
                    print(f'Push reference Fz while moving: {reference:.2f} N', flush=True)
                if reference is None:
                    if elapsed >= CAP_STORE_PUSH_SETTLE_S:
                        samples.append(force[2])
                    opposing = rest[2] - force[2]
                    log.add(force, opposing)
                    if math.dist(force[:3], rest) >= CAP_STORE_CONTACT_FORCE_N:
                        self.stop_motion()
                        self.wait_for_motion()
                        outcome = 'collision'
                        raise RuntimeError('Unexpected contact right after starting to push the cap in.')
                else:
                    opposing = reference - force[2]
                    log.add(force, opposing)
                    if opposing >= force_limit:
                        self.stop_motion()
                        self.wait_for_motion()
                        outcome = 'contact'
                        print(f'Contact: force against the push {opposing:.2f} N '
                              f'(Fz {force[2]:.2f}, reference {reference:.2f}).', flush=True)
                        return True
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    motion_started = True
                elif motion_started or time.monotonic() >= start_deadline:
                    outcome = 'finished'
                    return False
                time.sleep(FORCE_SAMPLE_INTERVAL)
        except BaseException:
            self.stop_motion()
            raise
        finally:
            log.close(outcome)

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
            if self.cap_open_move(
                [x_mm, y_mm, 0.0, 0.0, 0.0, 0.0], CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION,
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

    def cap_open_move(self, increments, velocity, acceleration) -> bool:
        """cap_open tool-relative move. Watches the force only when CAP_OPEN_USE_FORCE; returns True on contact."""
        # CAP_OPEN_USE_FORCE 가 False 면 힘을 읽지 않고 그냥 움직인다 (접촉 판정 없음 → 항상 False).
        if CAP_OPEN_USE_FORCE:
            return self.move_tool_watching_force(increments, velocity, acceleration, CAP_OPEN_CONTACT_FORCE_N)
        self.move_tool_relative_position(increments, velocity, acceleration)
        return False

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
                    if self.cap_open_move(
                        [bx, by, advance, 0.0, 0.0, 0.0],
                        CAP_SERVO_VELOCITY,
                        CAP_SERVO_ACCELERATION,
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
                if not handle_seen:
                    # 손잡이 각도를 한 번도 못 쟀으면 손가락 각도를 모른다 → 들어가지 않는다
                    # (2026-12-03 실측: 캡 박스만 보고 접근하다 둘 다 놓쳐 각도 없이 끝까지 들어감)
                    raise RuntimeError(
                        f'Lost the cap with {remaining:.0f} mm left and the handle angle was never measured, '
                        'so the fingers cannot be aligned. Not going in.'
                    ) from error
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
                if self.cap_open_move(
                    [x_mm, y_mm, advance, 0.0, 0.0, rz_command],
                    CAP_SERVO_VELOCITY,
                    CAP_SERVO_ACCELERATION,
                ):
                    return z_mm - advance, True
                self._wait(CAP_SERVO_SETTLE_TIME)  # 멈춰서 가라앉은 뒤 다시 잰다
            remaining = z_mm - advance
            if at_stop and final_checks > CAP_SERVO_FINAL_CHECKS:
                print(f'Servo: still off after {CAP_SERVO_FINAL_CHECKS} re-checks; using last correction.', flush=True)
                return remaining, False
        return remaining, False

    # ===== cap_open (2026-12-03 판: cap_open_1203.zip 의 wrist_cap_open.py 0~9단계를 옮김) =====
    # 사람 확인(s)·마우스 보정 없이 차례로 한다. 부분 동작(cap_open_start ~ cap_open_retract)은 r 메뉴에서 이름으로 실행.
    def cap_open(self) -> None:
        """Remove the fuel-door cap: start joints, align, turn the fingers, approach, push, grip, unscrew, pull."""
        try:
            self.cap_open_start()     # 0·1
            self.cap_open_align()     # 2
            self.cap_open_turn()      # 3
            self.cap_open_approach()  # 4
            self.cap_open_near_fix()  # 5
            self.cap_open_push()      # 6
            self.cap_open_grip()      # 7
            self.cap_open_unscrew()   # 8
            self.cap_open_retract()   # 9
        except BaseException:
            self._capo_release_compliance()
            raise

    def cap_open_start(self) -> None:
        """cap_open 0-1: gripper TCP, joint move to CAP_OPEN_START_J (unless already there), reset the state."""
        if self.cap_vision is None:
            raise NotImplementedError('Cap handle vision is not connected (cap_vision is None).')
        self.clear_markers()
        self.ensure_gripper_tcp()  # 카메라 보정이 그리퍼 TCP(240mm) 기준
        now = self.get_current_joint_positions()
        if sum(abs(a - b) for a, b in zip(now, CAP_OPEN_START_J)) < CAP_OPEN_START_TOL_DEG:
            print(f'Already at the cap_open start joints {format_pose(now)}.', flush=True)
        else:
            print(f'Cap start: {format_pose(now)} -> {format_pose(CAP_OPEN_START_J)} (joint move)', flush=True)
            self.move_joints(list(CAP_OPEN_START_J), CAP_OPEN_START_VELOCITY, CAP_OPEN_START_ACCELERATION)
        self.capo = {'handle_base': None, 'jumps': 0, 'off_base': np.zeros(3), 'handle_top': None, 'pushed': False}

    def cap_open_align(self) -> None:
        """cap_open 2: close the gripper, then shift + camera turn (J6) + ry tilt in one joint move."""
        self._capo_state()
        self.nozzle_gripper_move(0.0, 1.5)  # 원본 close_gripper (40N) 와 같음
        self._capo_turn_and_tilt(CAP_OPEN_VIEW_TURN_DEG, CAP_OPEN_ALIGN_RY_DEG, CAP_OPEN_ALIGN_RY_FRAME,
                                 CAP_OPEN_SHIFT_MM)
        print(f'Camera turned; joints now {format_pose(self.get_current_joint_positions())} '
              '(the cap should be near the image center).', flush=True)

    def cap_open_turn(self) -> None:
        """cap_open 3: measure the handle (fresh), turn the fingers across the bar once, apply the target offset."""
        state = self._capo_state()
        (x_mm, y_mm, z_mm, rz), count, spread = self._capo_measure_handle(fresh=True)
        if abs(rz) >= CAP_OPEN_RZ_MIN_DEG:
            print(f'Turning the fingers {rz:+.1f} deg to the bar angle (once).', flush=True)
            self._capo_turn_j6(rz)
        x_off, y_off = CAP_OPEN_TARGET_OFFSET_MM
        state['off_base'] = self._capo_tcp_matrix()[:3, :3] @ np.array([x_off, y_off, 0.0])
        print(f'Bar angle matched (rz {rz:+.1f} deg, {count}/{CAP_OPEN_MEASURE_FRAMES} frames, spread {spread[2]:.1f} deg); '
              f'target offset TCP x {x_off:+.2f} y {y_off:+.2f} mm.', flush=True)

    def cap_open_approach(self) -> None:
        """cap_open 4: go down CAP_OPEN_APPROACH_STEP_MM at a time, correcting sideways, to CAP_OPEN_STOP_MM in front."""
        state = self._capo_state()
        for move in range(1, CAP_OPEN_APPROACH_MAX_MOVES + 1):
            (x_mm, y_mm, z_mm, rz), _, _ = self._capo_measure_handle()
            down = max(0.0, min(CAP_OPEN_APPROACH_STEP_MM, z_mm - CAP_OPEN_STOP_MM))
            print(f'Down {move}: {z_mm:.0f} mm to the handle top -> side x {x_mm:+.1f} y {y_mm:+.1f}, '
                  f'down +{down:.0f} mm (rz left {rz:+.1f} deg, not turning)', flush=True)
            if self._capo_move_watch(x_mm, y_mm, down, CAP_OPEN_MOVE_VELOCITY, CAP_OPEN_MOVE_ACCELERATION):
                raise RuntimeError('Touched something while going down; stopped there. Check the robot.')
            self._wait(CAP_OPEN_SETTLE_TIME)
            state['handle_top'] = z_mm - down
            if state['handle_top'] <= CAP_OPEN_STOP_MM + 0.5:
                print(f'{state["handle_top"]:.0f} mm in front of the handle top ({move} moves).', flush=True)
                return
        raise RuntimeError(f'Still {state["handle_top"]:.0f} mm from the handle top after '
                           f'{CAP_OPEN_APPROACH_MAX_MOVES} moves; stopped.')

    def cap_open_near_fix(self) -> None:
        """cap_open 5: open the gripper to CAP_OPEN_GRIP_OPEN_MM, look again close up, correct sideways only."""
        from robo_shot_bridge.cap_vision import CapVisionError

        state = self._capo_state()
        if state['handle_top'] is None:
            raise RuntimeError('Run cap_open_approach first (no handle distance).')
        self.nozzle_gripper_move(CAP_OPEN_GRIP_OPEN_MM, 1.0)
        self._wait(CAP_OPEN_SETTLE_TIME)
        try:
            (x_mm, y_mm, z_mm, _), count, _ = self._capo_measure_handle(allow_memory=False)
        except CapVisionError:
            print('Handle not seen close up; keeping the step-4 position.', flush=True)
            return
        if math.hypot(x_mm, y_mm) > CAP_OPEN_NEAR_FIX_MAX_MM:
            print(f'Close-up correction ({x_mm:+.1f}, {y_mm:+.1f}) mm is over {CAP_OPEN_NEAR_FIX_MAX_MM:g} mm; '
                  'treated as a wrong reading, not moving.', flush=True)
            return
        if self._capo_move_watch(x_mm, y_mm, 0.0, CAP_OPEN_MOVE_VELOCITY, CAP_OPEN_MOVE_ACCELERATION):
            raise RuntimeError('Touched something during the sideways correction; stopped there.')
        state['handle_top'] = z_mm
        print(f'Close-up sideways correction x {x_mm:+.1f} y {y_mm:+.1f} mm ({count} frames).', flush=True)

    def cap_open_push(self) -> None:
        """cap_open 6: push along tool z up to handle top + CAP_OPEN_PUSH_PAST_TOP_MM, stopping at CAP_OPEN_CONTACT_N."""
        state = self._capo_state()
        if state['pushed']:
            print('Already pushed in (cap_open_push done); not moving again.', flush=True)
            return
        if state['handle_top'] is None:
            raise RuntimeError('Run cap_open_approach first (no handle distance).')
        final = state['handle_top'] + CAP_OPEN_PUSH_PAST_TOP_MM
        print(f'Push along tool z up to {final:.0f} mm (handle top + {CAP_OPEN_PUSH_PAST_TOP_MM:g}), '
              f'stopping at {CAP_OPEN_CONTACT_N:g} N, {CAP_OPEN_FINAL_VELOCITY:g} mm/s', flush=True)
        hit = self._capo_move_watch(0.0, 0.0, final, CAP_OPEN_FINAL_VELOCITY, CAP_OPEN_FINAL_ACCELERATION)
        state['pushed'] = True
        if not hit:
            raise RuntimeError(f'No contact up to the handle top + {CAP_OPEN_PUSH_PAST_TOP_MM:g} mm; not gripping. '
                               'Check the position.')
        print(f'Contact ({CAP_OPEN_CONTACT_N:g} N); stopped there.', flush=True)

    def cap_open_grip(self) -> None:
        """cap_open 7: compliance on, close the gripper, check the width (compliance stays on for the unscrew)."""
        self._capo_state()
        if not getattr(self, 'capo_compliance', False):
            self.start_task_compliance(CAP_OPEN_COMPLIANCE_STIFFNESS)
            self.capo_compliance = True
            self._wait(CAP_OPEN_COMPLIANCE_SETTLE_TIME)
        try:
            self.nozzle_gripper_move(0.0, 1.5)
            width = self.nozzle_gripper_width()
            if width is None or width <= CAP_OPEN_GRIP_MIN_MM:
                self.nozzle_gripper_move(CAP_OPEN_GRIP_OPEN_MM, 1.0)
                raise RuntimeError(f'Cap handle not gripped (width {width} mm <= {CAP_OPEN_GRIP_MIN_MM:g}); '
                                   'opened the gripper, compliance off.')
        except BaseException:
            self._capo_release_compliance()
            raise
        print(f'Gripped (width {width:.1f} mm); compliance stays on.', flush=True)

    def cap_open_unscrew(self) -> None:
        """cap_open 8: turn the tool CAP_OPEN_UNSCREW_DEG about z (under compliance), then compliance off."""
        try:
            print(f'Turning the tool z {CAP_OPEN_UNSCREW_DEG:+g} deg (compliance on).', flush=True)
            self.move_tool_relative_position([0.0, 0.0, 0.0, 0.0, 0.0, CAP_OPEN_UNSCREW_DEG],
                                             CAP_OPEN_ROTATE_VELOCITY, CAP_OPEN_ROTATE_ACCELERATION)
        finally:
            self._capo_release_compliance()

    def cap_open_retract(self) -> None:
        """cap_open 9: back off CAP_OPEN_RETRACT_MM, check the grip, switch to CAP_TCP."""
        self.move_tool_relative_position([0.0, 0.0, -CAP_OPEN_RETRACT_MM, 0.0, 0.0, 0.0],
                                         CAP_OPEN_RETRACT_VELOCITY, CAP_OPEN_RETRACT_ACCELERATION)
        width = self.nozzle_gripper_width()
        if width is None or width <= CAP_OPEN_GRIP_MIN_MM:
            raise RuntimeError(f'The cap seems lost while pulling it out (width {width} mm).')
        print(f'Cap pulled out (width {width:.1f} mm).', flush=True)
        self.clear_markers()
        self.select_cap_tcp()  # 다음 동작(cap_store)은 쥔 캡 끝 TCP 기준

    # --- cap_open 보조 ---
    def _capo_state(self) -> dict:
        state = getattr(self, 'capo', None)
        if state is None:
            raise RuntimeError('Run cap_open_start first.')
        return state

    def _capo_release_compliance(self) -> None:
        if getattr(self, 'capo_compliance', False):
            self.capo_compliance = False
            self.release_compliance()
            print('Compliance off.', flush=True)

    def _capo_tcp_matrix(self) -> np.ndarray:
        from robo_shot_bridge import cap_vision as cv

        return cv.zyz_pose_to_matrix(self.get_current_cartesian_position())

    @staticmethod
    def _capo_rotation(axis: int, angle_deg: float) -> np.ndarray:
        """Rotation matrix about base axis 0/1/2 (x/y/z)."""
        a = math.radians(angle_deg)
        c, s = math.cos(a), math.sin(a)
        if axis == 0:
            return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])
        if axis == 1:
            return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])
        return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])

    def _capo_turn_j6(self, angle_deg: float) -> None:
        joints = self.get_current_joint_positions()
        target = joints[5] + angle_deg
        if target > 355.0:
            target -= 360.0
        elif target < -355.0:
            target += 360.0
        joints[5] = target
        self.move_joints(joints, CAP_OPEN_TURN_VELOCITY, CAP_OPEN_TURN_ACCELERATION)
        self._wait(CAP_OPEN_SETTLE_TIME)

    def _capo_rotate_about_tcp(self, axis: str, angle_deg: float, frame: str) -> None:
        """Rotate about the TCP point by angle_deg around axis rx/ry/rz of the base or tool frame (linear move)."""
        from robo_shot_bridge import cap_vision as cv

        current = self._capo_tcp_matrix()
        turn = self._capo_rotation({'rx': 0, 'ry': 1, 'rz': 2}[axis], angle_deg)
        target = current.copy()
        target[:3, :3] = current[:3, :3] @ turn if frame == 'tool' else turn @ current[:3, :3]
        pose = [float(v) for v in cv.matrix_to_zyz_pose(target)]
        print(f'  align {frame} {axis} {angle_deg:+g} deg -> {format_pose(pose)}', flush=True)
        self.move_task_position(pose, CAP_OPEN_ROTATE_TCP_VELOCITY, CAP_OPEN_ROTATE_TCP_VELOCITY)
        self._wait(CAP_OPEN_SETTLE_TIME)

    def _capo_turn_and_tilt(self, turn_deg, ry_deg, ry_frame, shift) -> None:
        """Shift + tool z turn (J6) + ry tilt as one joint move to the IK solution nearest now (J6 near now + turn).
        Without a good solution: shift, then J6, then ry as separate moves."""
        from robo_shot_bridge import cap_vision as cv

        current = self._capo_tcp_matrix()
        target = current.copy()
        turned = current[:3, :3] @ self._capo_rotation(2, turn_deg)
        tilt = self._capo_rotation(1, ry_deg)
        target[:3, :3] = turned @ tilt if ry_frame == 'tool' else tilt @ turned
        offset = np.asarray(shift, dtype=float)
        target[:3, 3] = current[:3, 3] + (current[:3, :3] @ offset if CAP_OPEN_SHIFT_FRAME == 'tool' else offset)
        pose = [float(v) for v in cv.matrix_to_zyz_pose(target)]
        now = np.asarray(self.get_current_joint_positions(), dtype=float)
        want = now[5] + turn_deg  # J6 는 돌리려는 쪽 (±360 중 가까운 값)
        candidates = []
        for solution_space in range(8):
            try:
                joints = np.asarray(self.inverse_kinematics(pose, solution_space), dtype=float)[:6]
            except RuntimeError:
                continue
            if np.any(np.abs(joints) > 360.0):
                continue
            joints[5] = min((joints[5] + k * 360.0 for k in (-1, 0, 1)), key=lambda v: abs(v - want))
            if abs(joints[5]) > 355.0:
                continue
            candidates.append(joints)
        if candidates:
            best = min(candidates, key=lambda c: float(np.abs(c[:5] - now[:5]).sum() + abs(c[5] - want)))
            jump = np.abs(best[:5] - now[:5])
            if abs(best[2]) <= CAP_OPEN_ALIGN_MAX_J3_DEG and jump.max() <= CAP_OPEN_ALIGN_MAX_JUMP_DEG:
                print(f'Shift {tuple(shift)} + camera {turn_deg:+g} deg + {ry_frame} ry {ry_deg:+g} deg in one joint move: '
                      f'{format_pose(now)} -> {format_pose(best)}', flush=True)
                self.move_joints(best.tolist(), CAP_OPEN_TURN_VELOCITY, CAP_OPEN_TURN_ACCELERATION)
                self._wait(CAP_OPEN_SETTLE_TIME)
                return
            print(f'One-move joints look wrong (J1-J5 change up to {jump.max():.0f} deg, J3 {best[2]:.0f} deg); '
                  'moving in parts.', flush=True)
        else:
            print('No IK solution for the aligned pose; moving in parts.', flush=True)
        if any(shift):
            cur = self.get_current_cartesian_position()
            d = current[:3, :3] @ offset if CAP_OPEN_SHIFT_FRAME == 'tool' else offset
            moved = [cur[0] + d[0], cur[1] + d[1], cur[2] + d[2], *cur[3:6]]
            print(f'  shift {CAP_OPEN_SHIFT_FRAME} {tuple(shift)} -> {format_pose(moved)}', flush=True)
            self.move_task_position(moved, CAP_OPEN_MOVE_VELOCITY, CAP_OPEN_MOVE_ACCELERATION)
            self._wait(CAP_OPEN_SETTLE_TIME)
        self._capo_turn_j6(turn_deg)
        if ry_deg:
            self._capo_rotate_about_tcp('ry', ry_deg, ry_frame)

    def _capo_analyze(self, color, depth, camera, intrinsics):
        """One frame: handle top point (TCP mm) and finger rz (deg), or None. camera = TCP -> camera 4x4."""
        detector, handle_model = self.cap_vision._load_models()
        with self.cap_vision._model_lock:
            obb = handle_model.predict(color, imgsz=960, conf=CAP_OPEN_OBB_CONF, verbose=False)[0]
            det = detector.predict(color, imgsz=960, conf=CAP_OPEN_DETECT_CONF, verbose=False)[0]
        caps = [(box, float(conf)) for box, cls, conf in zip(det.boxes.xyxy.tolist(), det.boxes.cls.int().tolist(),
                                                              det.boxes.conf.tolist())
                if det.names[cls] == 'fuel_cap_attached']
        cap = max(caps, key=lambda t: t[1])[0] if caps else None
        if obb.obb is None or len(obb.obb) == 0 or depth is None:
            return None
        xywhr = obb.obb.xywhr.cpu().numpy()
        confs = obb.obb.conf.cpu().numpy()
        index = list(range(len(confs)))
        if cap is not None:  # 캡 박스 안의 손잡이 우선
            inside = [i for i in index if cap[0] <= xywhr[i][0] <= cap[2] and cap[1] <= xywhr[i][1] <= cap[3]]
            index = inside or index
        i = max(index, key=lambda k: confs[k])
        cx, cy, w, h, r = [float(v) for v in xywhr[i]]
        if w < h:
            w, h, r = h, w, r + math.pi / 2
        axis = np.array([math.cos(r), math.sin(r)])  # 이미지에서 막대 방향
        fx, fy, ppx, ppy = intrinsics

        def depth_at(u, v):
            rows, cols = depth.shape
            u, v = int(round(u)), int(round(v))
            if not (0 <= u < cols and 0 <= v < rows):
                return None
            p = CAP_OPEN_DEPTH_PATCH
            patch = depth[max(v - p, 0):min(v + p + 1, rows), max(u - p, 0):min(u + p + 1, cols)]
            patch = patch[patch > 0]
            return float(np.median(patch)) if patch.size else None

        def deproject(u, v, z):
            return np.array([(u - ppx) * z / fx, (v - ppy) * z / fy, z])

        z = depth_at(cx, cy)
        if z is None:
            return None
        point = (camera @ np.array([*deproject(cx, cy, z), 1.0]))[:3]
        end1 = np.array([cx, cy]) + axis * w * CAP_OPEN_BAR_SAMPLE
        end2 = np.array([cx, cy]) - axis * w * CAP_OPEN_BAR_SAMPLE
        z1, z2 = depth_at(*end1), depth_at(*end2)
        if z1 is not None and z2 is not None and abs(z1 - z2) < 0.5 * w:
            bar_camera = deproject(*end1, z1) - deproject(*end2, z2)  # 막대 3D 방향
        else:
            bar_camera = np.array([axis[0], axis[1], 0.0])
        bar_tcp = camera[:3, :3] @ bar_camera
        bar_deg = math.degrees(math.atan2(bar_tcp[1], bar_tcp[0]))
        rz = (bar_deg + 90.0 - CAP_OPEN_FINGER_AXIS_DEG + 90.0) % 180.0 - 90.0
        return float(point[0]), float(point[1]), float(point[2]), rz

    def _capo_measure(self):
        """CAP_OPEN_MEASURE_FRAMES frames: median (x, y, z, rz) in the TCP frame, frames seen, spread."""
        from robo_shot_bridge.cap_vision import CapVisionError

        if getattr(self, '_nozzle_t_g2c', None) is None:
            self._nozzle_t_g2c = load_nozzle_camera()  # 그리퍼 TCP(240mm) -> 카메라
        camera = self._nozzle_t_g2c
        intrinsics = self.cap_vision.intrinsics()
        pairs = self.cap_vision._fresh_frames_with_depth(CAP_OPEN_MEASURE_FRAMES)
        found = [h for h in (self._capo_analyze(c, d, camera, intrinsics) for c, d in pairs) if h is not None]
        if not found:
            raise CapVisionError(f'Cap handle not seen (0/{CAP_OPEN_MEASURE_FRAMES} frames).')
        values = np.array(found, dtype=float)
        first = values[0, 3]
        values[:, 3] = first + ((values[:, 3] - first + 90.0) % 180.0 - 90.0)  # 180° 주기 각도를 한쪽으로 모음
        x_mm, y_mm, z_mm, rz = np.median(values, axis=0)
        rz = (rz + 90.0) % 180.0 - 90.0
        spread = (float(np.ptp(values[:, 0])), float(np.ptp(values[:, 1])), float(np.ptp(values[:, 3])))
        print(f'  handle ({len(found)}/{CAP_OPEN_MEASURE_FRAMES}): x {x_mm:+.1f} y {y_mm:+.1f} z {z_mm:.0f} mm, '
              f'rz {rz:+.1f} deg, spread x {spread[0]:.1f} y {spread[1]:.1f} mm rz {spread[2]:.1f} deg', flush=True)
        return (float(x_mm), float(y_mm), float(z_mm), float(rz)), len(found), spread

    def _capo_measure_handle(self, fresh=False, allow_memory=True):
        """Measure + remember the handle in base coordinates; returns the target (handle + offset) in the TCP frame.

        Not seen: use the remembered handle (unless allow_memory is False). Seen but over CAP_OPEN_HANDLE_JUMP_MM from
        memory: use memory, unless that happens CAP_OPEN_HANDLE_JUMP_ACCEPT times in a row. fresh: start memory again.
        """
        from robo_shot_bridge.cap_vision import CapVisionError

        state = self._capo_state()
        tcp = self._capo_tcp_matrix()
        try:
            (x_mm, y_mm, z_mm, rz), count, spread = self._capo_measure()
        except CapVisionError:
            if not allow_memory or state['handle_base'] is None:
                raise
            h = (np.linalg.inv(tcp) @ np.array([*state['handle_base'], 1.0]))[:3]
            print(f'  handle not seen -> remembered position: TCP x {h[0]:+.1f} y {h[1]:+.1f} z {h[2]:.0f} mm',
                  flush=True)
            return self._capo_with_offset(tcp, (float(h[0]), float(h[1]), float(h[2]), 0.0)), 0, (0.0, 0.0, 0.0)
        base = (tcp @ np.array([x_mm, y_mm, z_mm, 1.0]))[:3]
        if fresh or state['handle_base'] is None:
            state['handle_base'], state['jumps'] = base, 0
        else:
            distance = float(np.linalg.norm(base - state['handle_base']))
            if distance > CAP_OPEN_HANDLE_JUMP_MM and state['jumps'] + 1 < CAP_OPEN_HANDLE_JUMP_ACCEPT:
                state['jumps'] += 1
                h = (np.linalg.inv(tcp) @ np.array([*state['handle_base'], 1.0]))[:3]
                print(f'  {distance:.0f} mm from memory (jump {state["jumps"]}) -> remembered position: '
                      f'x {h[0]:+.1f} y {h[1]:+.1f} z {h[2]:.0f} mm', flush=True)
                return self._capo_with_offset(tcp, (float(h[0]), float(h[1]), float(h[2]), rz)), count, spread
            if distance > CAP_OPEN_HANDLE_JUMP_MM:
                print(f'  {distance:.0f} mm from memory {CAP_OPEN_HANDLE_JUMP_ACCEPT} times in a row -> accepting it',
                      flush=True)
            state['handle_base'], state['jumps'] = base, 0
        self.mark_target(state['handle_base'], 'handle')
        return self._capo_with_offset(tcp, (x_mm, y_mm, z_mm, rz)), count, spread

    def _capo_with_offset(self, tcp, handle):
        """Add the target offset (kept in base, only its TCP x, y part) to a TCP-frame handle point."""
        x_mm, y_mm, z_mm, rz = handle
        off_base = self._capo_state()['off_base']
        if not np.any(off_base):
            return handle
        off = tcp[:3, :3].T @ off_base
        return x_mm + float(off[0]), y_mm + float(off[1]), z_mm, rz

    def _capo_move_watch(self, dx, dy, dz, velocity, acceleration) -> bool:
        """Tool-frame straight move watching the force; True if it stopped on contact (CAP_OPEN_CONTACT_N).

        Reference = median of CAP_OPEN_FORCE_REST_SAMPLES readings at rest. While moving, the median of the last
        CAP_OPEN_FORCE_WINDOW readings is compared (3-axis change), after CAP_OPEN_FORCE_SETTLE_MM of travel.
        """
        from DSR_ROBOT2 import DR_STATE_IDLE
        from robo_shot_bridge import cap_vision as cv

        tcp = self._capo_tcp_matrix()
        start = tcp[:3, 3].copy()
        step = np.eye(4)
        step[:3, 3] = [dx, dy, dz]
        target = [float(v) for v in cv.matrix_to_zyz_pose(tcp @ step)]

        def force():
            return np.array([float(v) for v in self.get_tool_force(self._base_reference)[:3]])

        rest = np.median(np.array([force() for _ in range(CAP_OPEN_FORCE_REST_SAMPLES)]), axis=0)
        window = []
        self.start_task_position(target, velocity, acceleration)
        started, began = False, time.monotonic()
        try:
            while True:
                window = (window + [force()])[-CAP_OPEN_FORCE_WINDOW:]
                change = float(np.linalg.norm(np.median(np.array(window), axis=0) - rest))
                moved = float(np.linalg.norm(np.array(self.get_current_cartesian_position()[:3]) - start))
                if change > CAP_OPEN_ABORT_N:
                    self.stop_motion()
                    raise RuntimeError(f'Force too large ({change:.0f} N); stopped.')
                if moved > CAP_OPEN_FORCE_SETTLE_MM and len(window) >= 5 and change >= CAP_OPEN_CONTACT_N:
                    self.stop_motion()
                    self._wait(0.3)
                    print(f'  contact: force {change:.1f} N after {moved:.1f} mm', flush=True)
                    return True
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    started = True
                elif started or time.monotonic() - began > 3.0:
                    if not started and moved < 1.0:
                        raise RuntimeError('The move did not start; check the alarm and whether the target is reachable.')
                    return False
        except BaseException:
            self.stop_motion()
            raise

    def cap_open_old(self) -> None:
        """Previous cap_open (before 2026-12-03): cap box first, B-side turn, 15 mm servo steps."""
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
        self.clear_markers()
        self.ensure_gripper_tcp()
        if self.starts_at_cover_open_end():
            pass  # cover_open 이 끝난 자리에서 바로 시작 (시작 자세로 옮기지 않음)
        elif poses.CAP_OPEN_START is not None:
            self.move_task_position(
                poses.CAP_OPEN_START,
                COVER_START_VELOCITY,
                COVER_START_ACCELERATION,
            )
        else:
            self.move_to_tilted_cap_start()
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
            contacted = self.cap_open_move(
                [0.0, 0.0, final, 0.0, 0.0, 0.0],
                CAP_FINAL_APPROACH_VELOCITY,
                CAP_FINAL_APPROACH_ACCELERATION,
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
        self.clear_markers()  # 성공하면 지운다 (오류로 멈추면 어디를 향했는지 볼 수 있게 남긴다)
        self.select_cap_tcp()  # 이제부터 TCP = 쥔 캡 끝

    def cap_store(self) -> None:
        """Put the removed cap on the holder using the taught poses shifted by the measured holder."""
        # 시작 조건: cap_open 이 끝나 캡 손잡이를 쥔 자세. 티칭 파일(holder_dots --teach)이 있어야 한다.
        self.cap_store_approach()
        self.cap_store_insert()
        self.cap_store_leave()

    def cap_store_approach(self) -> None:
        """cap_store part 1: go to the taught view pose, measure the holder, move to above the shifted pose A."""
        from robo_shot_bridge import dot_vision as dv

        if self.cap_vision is None:
            raise NotImplementedError('Cap holder vision is not connected (cap_vision is None).')
        if not dv.TEACH_FILE.exists():
            raise NotImplementedError(f'No teach record ({dv.TEACH_FILE}); run holder_dots --teach.')
        record = json.loads(dv.TEACH_FILE.read_text())
        taught = {key: np.array(record[key], dtype=float) for key in ('view', 'a', 'b', 'c')}
        taught_holder = (record['holder']['middle'], record['holder']['angle_deg'])
        self.dot_store_poses = None
        self.clear_markers()
        self.require_cap_gripped('before cap_store')
        self.ensure_cap_tcp()
        self.return_to_cover_start()
        self.move_to_cap_store_view()
        view = self.pose_for_flange(taught['view'], CAP_TCP_OFFSET[2])
        print(f'Moving to the taught view pose: {format_pose(view)}', flush=True)
        self.move_to_pose_by_joints(view, self.get_current_joint_positions())
        self._wait(CAP_SERVO_SETTLE_TIME)
        self.require_flange_at(taught['view'], 'the taught view pose')
        self.require_tf_matches_controller()

        middle, angle = dv.measure_holder(self.cap_vision, DOT_STORE_COUNT)
        shift = np.asarray(middle) - np.asarray(taught_holder[0])
        turn = (angle - taught_holder[1] + 180.0) % 360.0 - 180.0
        print(f'Holder moved since teaching: {np.round(shift, 1)} mm, turned {turn:+.1f} deg.', flush=True)
        if (np.linalg.norm(shift) > DOT_STORE_MAX_SHIFT_MM or abs(shift[2]) > DOT_STORE_MAX_HEIGHT_MM
                or abs(turn) > DOT_STORE_MAX_TURN_DEG):
            raise RuntimeError('The measured holder is too far from the taught one; not moving to it.')
        poses_now = {key: dv.shift_pose(taught[key], taught_holder, (middle, angle)) for key in ('a', 'b', 'c')}
        poses_now['above'] = poses_now['a'].copy()
        poses_now['above'][2, 3] += DOT_STORE_ABOVE_MM
        current = self.get_current_joint_positions()
        for key, flange in poses_now.items():
            if self.nearest_joint_solution(self.pose_for_flange(flange, CAP_TCP_OFFSET[2]), current) is None:
                raise RuntimeError(f'Shifted pose {key.upper()} is not reachable.')
        self.move_flange_watching_force(
            poses_now['above'], CAP_TCP_OFFSET[2], DOT_STORE_APPROACH_VELOCITY, 'above A')
        self.dot_store_poses = dict(poses_now, view=taught['view'])

    def cap_store_insert(self) -> None:
        """cap_store part 2: down to A, to B, then push until the cap lightly touches the cover (stays gripped)."""
        stored = self.require_dot_store_at('above')
        self.require_cap_gripped('before putting the cap in')
        self.ensure_cap_tcp()  # TCP = 캡 끝이므로 캡 끝이 직선으로 간다
        self.lower_cap(stored)
        self.seat_cap_against_cover(stored)

    def lower_cap(self, stored: dict) -> None:
        """Down from above A through A to B; stop on DOT_STORE_DOWN_FORCE_N from below.

        Contact within DOT_STORE_DOWN_SEATED_MM of B's height counts as set down; higher up it raises.
        """
        reference = None
        for key in ('a', 'b'):
            contacted, reference = self.move_down_watching_support(stored[key], key.upper(), reference)
            if not contacted:
                continue
            height = float(self.get_current_tool_flange_position()[2] - stored['b'][2, 3])
            if height > DOT_STORE_DOWN_SEATED_MM:
                raise RuntimeError(f'The cap touched something {height:.0f} mm above B while going down; '
                                   'still gripping. Check it by eye.')
            print(f'The cap rests {height:.1f} mm above B; going on to the push.', flush=True)
            return

    def move_down_watching_support(self, flange, name: str, reference):
        """Move CAP_TCP to flange watching the base +z force; return (contacted, reference force N).

        The reference is averaged while already moving and carried over to the next leg.
        """
        from DSR_ROBOT2 import DR_STATE_IDLE
        from robo_shot_bridge import cap_vision as cv

        now = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        up = now[:3, :3].T @ np.array([0.0, 0.0, 1.0])  # 베이스 +z 를 툴 좌표로 (get_tool_force 는 툴 좌표)
        pose = self.pose_for_flange(flange, CAP_TCP_OFFSET[2])
        self.mark_target(np.array(pose[:3]), name)  # 미리보기: 지금 향하는 목표
        print(f'Lowering to {name}: {format_pose(pose)}', flush=True)
        rest = self.read_force_baseline()
        log = ForceLog(f'dot_store down {name}', rest, DOT_STORE_DOWN_FORCE_N, pose)
        outcome = 'error'
        samples, over = [], 0
        self.start_task_position(pose, DOT_STORE_DOWN_VELOCITY, DOT_STORE_DOWN_VELOCITY)
        began = time.monotonic()
        started = False
        try:
            while True:
                force = self.get_tool_force()
                support = float(np.dot(force[:3], up))
                elapsed = time.monotonic() - began
                if reference is None and elapsed >= DOT_STORE_DOWN_SETTLE_S + DOT_STORE_DOWN_BASELINE_S and samples:
                    reference = sum(samples) / len(samples)
                change = 0.0 if reference is None else support - reference
                log.add(force, change)
                over = over + 1 if change >= DOT_STORE_DOWN_FORCE_N else 0
                if reference is None and elapsed >= DOT_STORE_DOWN_SETTLE_S:
                    samples.append(support)
                if math.dist(force[:3], rest) >= DOT_STORE_FORCE_N:
                    self.stop_motion()
                    self.wait_for_motion()
                    outcome = 'collision'
                    raise RuntimeError(f'Unexpected contact while lowering to {name}.')
                if over >= DOT_STORE_DOWN_SAMPLES:
                    self.stop_motion()
                    self.wait_for_motion()
                    outcome = 'contact'
                    print(f'Contact from below: {change:.2f} N.', flush=True)
                    return True, reference
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    started = True
                elif started or elapsed >= 1.0:
                    outcome = 'finished'
                    break
                time.sleep(FORCE_SAMPLE_INTERVAL)
        except BaseException:
            self.stop_motion()
            raise
        finally:
            log.close(outcome)
        self.require_flange_at(flange, name)
        return False, reference

    def seat_cap_against_cover(self, stored: dict) -> None:
        """From B push along the tool z under compliance until the cover pushes back; move B and C with it."""
        from robo_shot_bridge import cap_vision as cv

        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            contacted = self.push_until_opposing_force(
                DOT_STORE_SEAT_MAX_MM, CAP_STORE_PUSH_VELOCITY, CAP_STORE_PUSH_ACCELERATION, CAP_STORE_PUSH_FORCE_N,
            )
        except BaseException:
            self.stop_motion()
            raise
        finally:
            self.release_compliance()
        seated = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        extra = seated[:3, 3] - stored['b'][:3, 3]
        print(f'Pushed {np.linalg.norm(extra):.1f} mm past B.', flush=True)
        # 놓을 때(leave) 지금 자세를 B 로 보고, C 도 같은 만큼 옮긴다
        stored['c'] = stored['c'].copy()
        stored['c'][:3, 3] += extra
        stored['b'] = seated
        if not contacted:
            raise RuntimeError(f'The cap did not touch the cover within {DOT_STORE_SEAT_MAX_MM:g} mm past B; '
                               'still gripping. Check it by eye.')
        print('Cap touches the cover.', flush=True)

    def cap_store_leave(self) -> None:
        """cap_store part 3: open at B, go to C, back off, go via the view pose to COVER_START (no camera check)."""
        stored = self.require_dot_store_at('b')
        self.release_cap_partly()
        self.set_tcp(GRIPPER_TCP)
        self.move_flange_watching_force(stored['c'], GRIPPER_TCP_Z_MM, DOT_STORE_INSERT_VELOCITY, 'C')
        self.dot_store_poses = None
        back = stored['c'].copy()
        back[:3, 3] -= back[:3, 2] * DOT_STORE_RETREAT_MM
        self.move_flange_watching_force(back, GRIPPER_TCP_Z_MM, DOT_STORE_APPROACH_VELOCITY, 'back off')
        self.grip_open()  # 거치대에서 벗어난 뒤 끝까지 연다
        # 보기 자세는 COVER_START 로 돌아가는 길로만 지난다 (캡 거치 카메라 확인은 하지 않는다)
        self.move_flange_watching_force(stored['view'], GRIPPER_TCP_Z_MM, DOT_STORE_APPROACH_VELOCITY, 'view')
        self.clear_markers()
        current = self.get_current_cartesian_position()
        lifted = [current[0], current[1], current[2] + CAP_STORE_LIFT_MM, *current[3:6]]
        self.move_to_pose_by_joints(lifted, self.get_current_joint_positions())
        self.return_to_cover_start()
        print('Cap left on the holder (not checked by camera).', flush=True)

    def release_cap_partly(self) -> None:
        """Open the RG2 to DOT_STORE_RELEASE_WIDTH_MM, just enough to let go of the cap handle (Modbus width command) and verify it."""
        _, state = self.check_grip(0.0)
        if state.safety_error:
            raise RuntimeError(f'RG2 safety error ({state.describe()}); not releasing.')
        target = DOT_STORE_RELEASE_WIDTH_MM
        if state.width_mm >= target:
            raise RuntimeError(f'The gripper is already {state.width_mm:.1f} mm wide; '
                               f'opening to {target:g} mm would not release the cap.')
        print(f'Opening the gripper from {state.width_mm:.1f} to {target:.1f} mm.', flush=True)
        self.rg2.move(target, DOT_STORE_RELEASE_FORCE_N)
        self._wait(0.5)  # busy 가 켜지기 전에 읽지 않게
        _, state = self.check_grip(0.0)
        print(f'Cap release check: {state.describe()}', flush=True)
        if state.busy or state.grip_detected or abs(state.width_mm - target) > DOT_STORE_RELEASE_TOLERANCE_MM:
            raise RuntimeError(f'Cap release not confirmed ({state.describe()}); not moving.')

    def grip_partial_test(self) -> None:
        """Empty-gripper check of the partial opening: close, open partly, then open fully. No arm motion."""
        self.grip_close()
        self.release_cap_partly()
        self._wait(2.0)  # 눈으로 폭을 확인할 시간
        print(f'Still at: {self.read_gripper_state().describe()}', flush=True)
        self.grip_open()
        print(f'Fully open: {self.read_gripper_state().describe()}', flush=True)

    @staticmethod
    def pose_for_flange(flange, tcp_z_mm: float) -> list:
        """Task pose of a TCP tcp_z_mm along the tool z for the flange matrix (base, mm)."""
        from robo_shot_bridge import cap_vision as cv

        tool = np.eye(4)
        tool[2, 3] = tcp_z_mm
        return [float(v) for v in cv.matrix_to_zyz_pose(np.asarray(flange, dtype=float) @ tool)]

    def flange_error(self, flange) -> tuple:
        """(position error mm, rotation error deg) of the controller's flange pose against flange."""
        from robo_shot_bridge import cap_vision as cv

        now = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        cosine = (np.trace(now[:3, :3].T @ flange[:3, :3]) - 1.0) / 2.0
        return (float(np.linalg.norm(now[:3, 3] - flange[:3, 3])),
                math.degrees(math.acos(max(-1.0, min(1.0, cosine)))))

    def require_flange_at(self, flange, name: str) -> None:
        # 닿지 않는 목표는 컨트롤러가 거부해도 movel 이 성공으로 돌아오므로 실제 자세를 확인한다.
        distance, angle = self.flange_error(flange)
        if distance > DOT_STORE_POSE_TOLERANCE_MM or angle > DOT_STORE_POSE_TOLERANCE_DEG:
            raise RuntimeError(f'The robot is not at {name} (off by {distance:.1f} mm, {angle:.1f} deg).')

    def require_tf_matches_controller(self) -> None:
        # 티칭·측정은 TF, 이동은 컨트롤러 좌표를 쓴다. 둘이 다르면 움직이지 않는다.
        from robo_shot_bridge import dot_vision as dv

        self.require_flange_at(dv.base_to_flange(self.cap_vision), 'the TF flange pose (TF/controller mismatch)')

    def require_dot_store_at(self, key: str) -> dict:
        stored = getattr(self, 'dot_store_poses', None)
        if stored is None:
            raise RuntimeError('No holder measurement; run cap_store_approach first.')
        self.require_flange_at(stored[key], f'pose {key.upper()}')
        return stored

    def move_flange_watching_force(self, flange, tcp_z_mm: float, velocity: float, name: str,
                                   reference=None) -> None:
        """Straight move of the active TCP to the flange pose; stop and raise on a force change."""
        distance, angle = self.flange_error(flange)
        if distance < 0.5 and angle < 0.5:  # 티칭한 C 가 B 와 같은 경우 등: 길이 0 인 movel 은 보내지 않는다
            print(f'Already at {name}.', flush=True)
            return
        from DSR_ROBOT2 import DR_STATE_IDLE

        pose = self.pose_for_flange(flange, tcp_z_mm)
        self.mark_target(np.array(pose[:3]), name)  # 미리보기: 지금 향하는 목표
        print(f'Moving to {name}: {format_pose(pose)}', flush=True)
        def read():
            return self.get_tool_force() if reference is None else self.get_tool_force(reference)

        if reference is None:
            baseline = self.read_force_baseline()
        else:
            samples = [read()[:3] for _ in range(FORCE_BASELINE_SAMPLES)]
            baseline = [sum(sample[axis] for sample in samples) / len(samples) for axis in range(3)]
        log = ForceLog(f'dot_store {name}', baseline, DOT_STORE_FORCE_N, pose)
        outcome = 'error'
        self.start_task_position(pose, velocity, velocity)
        deadline = time.monotonic() + 1.0
        started = False
        try:
            while True:
                force = read()
                change = math.dist(force[:3], baseline)
                log.add(force, change)
                if change >= DOT_STORE_FORCE_N:
                    outcome = 'contact'
                    self.stop_motion()
                    self.wait_for_motion()
                    raise RuntimeError(f'Unexpected contact ({change:.1f} N) while moving to {name}.')
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    started = True
                elif started or time.monotonic() >= deadline:
                    outcome = 'finished'
                    break
                time.sleep(FORCE_SAMPLE_INTERVAL)
        except BaseException:
            self.stop_motion()
            raise
        finally:
            log.close(outcome)
        self.require_flange_at(flange, name)

    def cap_store_align(self) -> None:
        """cap_store part 1: carry the cap to CAP_STORE_VIEW, turn the camera, line up and go in to the holder."""
        # robot_control r 메뉴에서 따로 실행할 수 있다. 끝나면 캡이 거치대 앞(정렬 + 진입 완료)에서 멈춰 있다.
        if self.cap_vision is None:
            raise NotImplementedError('Cap holder vision is not connected (cap_vision is None).')
        self.cap_holder_base = None  # 이번 실행에서 잰 값만 쓴다
        self.require_cap_gripped('before cap_store')
        self.ensure_cap_tcp()
        self.return_to_cover_start()
        self.move_to_cap_store_view()
        print(f'Turning the tool {CAP_STORE_VIEW_FLIP_DEG:+g} deg so the camera looks at the cap holder.', flush=True)
        self.rotate_tool_z_with_joint6(CAP_STORE_VIEW_FLIP_DEG)
        self.raise_cap_in_base_z(CAP_STORE_START_RAISE_MM)
        try:
            remaining, height = self.approach_cap_holder_with_camera()
            self.enter_cap_holder(remaining, height)
            self.move_cap_over_holder()
        finally:
            self.clear_markers()

    def cap_store_push(self) -> None:
        """cap_store part 2: push the held cap in under compliance until it lightly touches the cover (gripper stays closed)."""
        # 정렬이 끝난 자리에서 따로 실행해 볼 수 있다. 툴 +z 로 밀므로 TCP 종류와 상관없다.
        self.require_cap_gripped('before pushing the cap in')
        self.push_cap_to_cover()

    def cap_store_release(self) -> None:
        """cap_store part 3: open the gripper, switch back to GRIPPER_TCP, back off 70 mm and return to COVER_START."""
        self.release_cap_and_retreat()

    def require_cap_gripped(self, when: str) -> None:
        """Raise unless the RG2 still reports the cap handle gripped."""
        if not CAP_GRIP_CHECK_ENABLED:
            return
        gripped, state = self.check_grip()
        print(f'Grip check ({when}): {state.describe()}', flush=True)
        if not gripped:
            raise RuntimeError(f'Cap is not gripped {when} ({state.describe()}).')

    def return_to_cover_start(self, speed_scale: float = 1.0) -> None:
        """Move to COVER_START with a joint move to the IK solution nearest the current joints."""
        # movel(직선)로 돌아가면 COVER_START(J5 약 17°, 손목 특이점 근처)에 가까워질 때 J4·J6 가 크게 휘돌아
        # 주유구 위치에 따라 관절 한계/속도 안전 한계를 넘어 멈춘다.
        # 그래서 COVER_START 의 역기구학 해 8개 중 지금 관절에서 가장 적게 움직이는 해를 골라 movej 로 간다.
        # 관절 이동은 각 관절이 시작값 → 끝값으로 곧게 움직이므로 양 끝이 한계 안이면 중간에도 한계를 넘지 않는다.
        # J1·J4·J6 은 ±360° 단위로 같은 자세가 여럿이라 한계(±CAP_JOINT6_LIMIT_DEG) 안에서 지금 값에 가장 가까운 것을 쓴다.
        cover_start = self.tcp_pose(poses.COVER_START)
        current = self.get_current_joint_positions()
        target = self.nearest_joint_solution(cover_start, current)
        if target is None:
            # 역기구학이 안 풀리면 예전처럼 지금 방향을 유지한 채 위치만 직선으로 옮긴다
            pose = list(cover_start[:3]) + list(self.get_current_cartesian_position()[3:6])
            print(f'No joint solution for COVER_START; moving linearly keeping the current orientation: '
                  f'{format_pose(pose)}', flush=True)
            self.move_task_position(pose, COVER_START_VELOCITY * speed_scale, COVER_START_ACCELERATION * speed_scale)
            return
        print(f'Returning to COVER_START by joint move: {format_pose(current)} -> {format_pose(target)}', flush=True)
        self.move_joints(target, CAP_RETURN_JOINT_VELOCITY * speed_scale, CAP_RETURN_JOINT_ACCELERATION * speed_scale)

    def nearest_joint_solution(self, pose, current):
        """Joint values reaching pose that are closest to current (all 8 IK solutions, ±360° wraps), or None."""
        best, best_cost = None, None
        for solution_space in range(8):
            try:
                joints = self.inverse_kinematics(pose, solution_space)
            except RuntimeError:
                continue
            if any(abs(v) > 360.0 for v in joints):  # 닿지 않는 자세면 ikin 이 수천 도의 엉터리 값을 준다
                continue
            joints = list(joints)
            for i in WRAPPING_JOINTS:
                options = [joints[i] + 360.0 * k for k in (-1, 0, 1)]
                options = [v for v in options if abs(v) <= CAP_JOINT6_LIMIT_DEG]
                if not options:
                    break
                joints[i] = min(options, key=lambda v: abs(v - current[i]))
            else:
                cost = sum(w * abs(j - c) for w, j, c in zip(JOINT_TRAVEL_WEIGHTS, joints, current))
                if best_cost is None or cost < best_cost:
                    best, best_cost = joints, cost
        return best

    def move_to_cap_store_view(self, speed_scale: float = 1.0) -> None:
        """Lift, turn to the CAP_STORE_VIEW orientation up there, then come down to CAP_STORE_VIEW_J, by joint moves."""
        # 가급적 관절 이동(movej)으로 간다 (직선 이동은 COVER_START 근처 손목 특이점·J6 한계에서 멈출 수 있다).
        # 1) 지금 자세 그대로 베이스 +z 로 CAP_STORE_LIFT_MM 위 → 지금 관절에서 가장 가까운 역기구학 해로 movej
        # 2) 그 높이에서 방향만 CAP_STORE_VIEW 의 방향으로 → CAP_STORE_VIEW_J 에 가장 가까운 해로 movej
        # 3) CAP_STORE_VIEW_J 로 movej (저장된 관절 값. 플랜지 자세가 같아 TCP 가 GripperCap 이어도 같은 값)
        # 역기구학이 안 풀리는 단계만 예전처럼 직선 이동으로 간다.
        current = self.get_current_cartesian_position()
        lifted = [current[0], current[1], current[2] + CAP_STORE_LIFT_MM, *current[3:6]]
        print(f'Lifting +z {CAP_STORE_LIFT_MM:g} mm: {format_pose(lifted)}', flush=True)
        self.move_to_pose_by_joints(lifted, self.get_current_joint_positions(), speed_scale)
        view = self.tcp_pose(poses.CAP_STORE_VIEW)
        turned = lifted[:3] + view[3:6]
        print(f'Turning up there to the cap holder view orientation: {format_pose(turned)}', flush=True)
        self.move_to_pose_by_joints(turned, poses.CAP_STORE_VIEW_J, speed_scale)
        print(f'Coming down to the cap holder view joints: {format_pose(poses.CAP_STORE_VIEW_J)}', flush=True)
        self.move_joints(list(poses.CAP_STORE_VIEW_J), CAP_RETURN_JOINT_VELOCITY * speed_scale,
                         CAP_RETURN_JOINT_ACCELERATION * speed_scale)
        self._wait(CAP_SERVO_SETTLE_TIME)

    def move_to_pose_by_joints(self, pose, reference_joints, speed_scale: float = 1.0) -> None:
        """movej to the IK solution of pose nearest reference_joints; movel to pose if there is none."""
        target = self.nearest_joint_solution(pose, reference_joints)
        if target is None:
            print(f'No joint solution for {format_pose(pose)}; moving linearly.', flush=True)
            self.move_task_position(pose, CAP_STORE_VIEW_VELOCITY * speed_scale, CAP_STORE_VIEW_ACCELERATION * speed_scale)
            return
        print(f'  joints {format_pose(target)}', flush=True)
        self.move_joints(target, CAP_RETURN_JOINT_VELOCITY * speed_scale, CAP_RETURN_JOINT_ACCELERATION * speed_scale)

    def measure_cap_holder_target(self):
        """Return (x_mm, y_mm, z_mm): the cap holder box center in the active TCP frame."""
        # 손목 카메라 + 깊이로 거치대 박스 중심 3D 점을 재서 지금 TCP(쥔 캡 끝) 좌표로 바꿉니다.
        from robo_shot_bridge import cap_vision as cv

        cx, cy, depth_mm, _ = self.cap_vision.measure_box_3d(CAP_STORE_HOLDER_CLASSES, 'cap holder')
        base_to_tcp = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())
        base_to_flange = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        x_mm, y_mm, z_mm = cv.handle_point_in_tcp(
            cx, cy, self.cap_vision.intrinsics(), depth_mm,
            self.cap_vision.flange_to_camera_pose(), base_to_tcp, base_to_flange,
        )
        x_mm += CAP_STORE_TRIM_MM[0]
        y_mm += CAP_STORE_TRIM_MM[1]
        self.cap_vision.set_status(f'tcp->cap holder {x_mm:+.1f},{y_mm:+.1f},{z_mm:.0f} mm')
        return x_mm, y_mm, z_mm

    def mark_target(self, aim_base, label: str = 'aim', holder_base=None) -> None:
        """Show the target on the camera preview as a cross (it follows the robot while it moves).

        aim_base: target point (base mm). A second cross shows where the tool axis crosses the target's depth
        (they overlap when aligned). holder_base: optional extra point (the measured holder center).
        """
        # 미리보기 창에 목표를 십자가로 그린다. 목표는 베이스에 고정, 손끝 축 점은 플랜지에 붙어 있어 이동하면 겹쳐 간다.
        set_markers = getattr(getattr(self, 'cap_vision', None), 'set_markers', None)
        if set_markers is None:
            return
        from robo_shot_bridge import cap_vision as cv

        aim = np.asarray(aim_base, dtype=float)
        flange = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        depth = float((np.linalg.inv(flange) @ np.append(aim, 1.0))[2])  # 플랜지 z(=툴 z) 방향 목표까지 거리
        markers = [('base', aim, label, MARKER_AIM_COLOR), ('flange', [0.0, 0.0, depth], 'axis', MARKER_AXIS_COLOR)]
        if holder_base is not None:
            markers.append(('base', np.asarray(holder_base, dtype=float), 'holder', MARKER_HOLDER_COLOR))
        set_markers(markers)

    def clear_markers(self) -> None:
        clear = getattr(getattr(self, 'cap_vision', None), 'clear_markers', None)
        if clear is not None:
            clear()

    def base_vector_in_tool(self, base_vector) -> np.ndarray:
        """A base-frame offset (x, y, z mm) expressed in the current tool frame."""
        from robo_shot_bridge import cap_vision as cv

        rotation = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())[:3, :3]
        return rotation.T @ np.asarray(base_vector, dtype=float)

    def base_z_in_tool(self, millimetres: float) -> np.ndarray:
        """A base +z offset of millimetres expressed in the current tool frame (x, y, z)."""
        return self.base_vector_in_tool([0.0, 0.0, millimetres])

    def raise_cap_in_base_z(self, millimetres: float) -> None:
        """Move the cap straight up (base z) keeping the tilt, watching the tool force."""
        up = self.base_z_in_tool(millimetres)
        print(f'Raising the cap +z {millimetres:g} mm (base).', flush=True)
        if self.move_tool_watching_force(
            [float(up[0]), float(up[1]), float(up[2]), 0.0, 0.0, 0.0],
            CAP_STORE_RAISE_VELOCITY,
            CAP_STORE_RAISE_ACCELERATION,
            CAP_STORE_CONTACT_FORCE_N,
        ):
            raise RuntimeError('Unexpected contact while raising the cap in front of the cap holder.')

    @staticmethod
    def cap_store_height(distance: float, start_distance: float) -> float:
        """Height above the holder center (base z) for this distance: START_RAISE far away, END_RAISE at the end."""
        span = start_distance - CAP_STORE_FINAL_GAP_MM
        fraction = 1.0 if span <= 0.0 else max(0.0, min(1.0, (distance - CAP_STORE_FINAL_GAP_MM) / span))
        return CAP_STORE_END_RAISE_MM + (CAP_STORE_START_RAISE_MM - CAP_STORE_END_RAISE_MM) * fraction

    def approach_cap_holder_with_camera(self):
        """Line the cap up with a point above the holder while approaching; return (remaining mm, height mm)."""
        # 지금 기울기를 유지한 채 멈춰서 거치대를 재고 → 옆 보정 + 조금 전진을 반복합니다 (회전 없음). 이동마다 힘을 봅니다.
        # 정렬 목표 = 거치대 중심 + 베이스 (CAP_STORE_BASE_X_OFFSET_MM, 0, 높이). 높이는 처음 잰 거리에서 CAP_STORE_START_RAISE_MM,
        # 다 들어갔을 때(CAP_STORE_FINAL_GAP_MM) CAP_STORE_END_RAISE_MM 이 되도록 남은 거리에 비례해 낮춘다.
        # 캡 끝에서 거치대까지 CAP_STORE_SERVO_STOP_MM 에 오면 제자리에서 다시 재 맞추고 (남은 거리, 그때 높이)를 돌려줍니다.
        from robo_shot_bridge import cap_vision as cv
        from robo_shot_bridge.cap_vision import CapVisionError

        remaining = None
        height = CAP_STORE_START_RAISE_MM
        start_distance = None
        final_checks = 0
        for step in range(CAP_STORE_SERVO_MAX_STEPS):
            try:
                x_mm, y_mm, z_mm = self.measure_cap_holder_target()
            except CapVisionError as error:
                if remaining is None:
                    raise RuntimeError(f'Cap holder not visible after turning the camera ({error}).') from error
                print(f'Camera lost the cap holder ({error}); continuing with {remaining:.0f} mm left.', flush=True)
                return remaining, height
            if start_distance is None:
                start_distance = z_mm
            advance = max(0.0, min(CAP_STORE_SERVO_STEP_MM, z_mm - CAP_STORE_SERVO_STOP_MM))
            height = self.cap_store_height(z_mm - advance, start_distance)  # 이번 이동이 끝났을 때의 높이
            offset = self.base_vector_in_tool(  # 거치대 중심 → 목표
                [CAP_STORE_BASE_X_OFFSET_MM, 0.0, height + CAP_STORE_AIM_Z_TRIM_MM])
            tx, ty = x_mm + offset[0], y_mm + offset[1]
            base_to_tcp = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())
            self.cap_holder_base = (base_to_tcp @ np.array([x_mm, y_mm, z_mm, 1.0]))[:3]  # 잰 거치대 중심 (베이스)
            self.mark_target((base_to_tcp @ np.array([tx, ty, z_mm + offset[2], 1.0]))[:3], 'aim',
                             (base_to_tcp @ np.array([x_mm, y_mm, z_mm, 1.0]))[:3])
            at_stop = advance <= 0.0
            print(f'Holder servo {step}: holder at ({x_mm:+.1f}, {y_mm:+.1f}, {z_mm:.0f}) mm, '
                  f'aim base x {CAP_STORE_BASE_X_OFFSET_MM:+g} z {height + CAP_STORE_AIM_Z_TRIM_MM:+.1f} mm -> move x {tx:+.1f} y {ty:+.1f} z +{advance:.0f}', flush=True)
            if at_stop and math.hypot(tx, ty) <= CAP_STORE_SERVO_TOLERANCE_MM:
                return z_mm, height
            if at_stop:
                final_checks += 1
            if self.move_tool_watching_force(
                [float(tx), float(ty), advance, 0.0, 0.0, 0.0],
                CAP_STORE_SERVO_VELOCITY,
                CAP_STORE_SERVO_ACCELERATION,
                CAP_STORE_CONTACT_FORCE_N,
            ):
                raise RuntimeError('Unexpected contact while lining the cap up with the cap holder.')
            self._wait(CAP_SERVO_SETTLE_TIME)
            remaining = z_mm - advance
            if at_stop and final_checks > CAP_STORE_SERVO_FINAL_CHECKS:
                print(f'Holder servo: still off after {CAP_STORE_SERVO_FINAL_CHECKS} re-checks; '
                      'using the last correction.', flush=True)
                return remaining, height
        if remaining is None:
            raise RuntimeError('Cap holder servo made no measurement.')
        return remaining, height

    def enter_cap_holder(self, remaining: float, height: float) -> None:
        """Go in along the tool z to CAP_STORE_FINAL_GAP_MM short of the holder, lowering to CAP_STORE_END_RAISE_MM."""
        distance = max(0.0, remaining - CAP_STORE_FINAL_GAP_MM)
        down = self.base_z_in_tool(CAP_STORE_END_RAISE_MM - height)  # 남은 높이만큼 내려가며 들어간다
        increments = [float(down[0]), float(down[1]), float(down[2]) + distance, 0.0, 0.0, 0.0]
        if math.hypot(*increments[:3]) < 0.5:
            print('Already at the cap holder entry point.', flush=True)
            return
        print(f'Going in +z {distance:.0f} mm, lowering {height - CAP_STORE_END_RAISE_MM:.1f} mm to '
              f'{CAP_STORE_END_RAISE_MM:g} mm above the holder center.', flush=True)
        if self.move_tool_watching_force(
            increments, CAP_STORE_ENTER_VELOCITY, CAP_STORE_ENTER_ACCELERATION, CAP_STORE_CONTACT_FORCE_N,
        ):
            raise RuntimeError('Unexpected contact while moving the cap in toward the cap holder.')

    def move_cap_over_holder(self) -> None:
        """Match the cap holder's tilt with the cap end fixed, then go straight in to just above the holder."""
        # 정렬이 끝난 자리(거치대 앞)에서: 1) 캡 끝(TCP)은 그대로 두고 기울기만 CAP_STORE_HOLDER 의 기울기로 (관절 이동)
        # 2) 그 기울기를 유지한 채 CAP_STORE_HOLDER 위치까지 곧게 들어간다 (힘 변화 감시). 캡이 거치대 위에 온다.
        from robo_shot_bridge import cap_vision as cv

        target = self.tcp_pose(poses.CAP_STORE_HOLDER)  # 지금 TCP(캡 끝)로 바꾼 같은 플랜지 위치
        current = self.get_current_cartesian_position()
        # 방향은 지금 자세에서 툴 z 만 거치대 자세의 툴 z 로 눕히는 최소 회전 (rz 는 그대로)
        holder = getattr(self, 'cap_holder_base', None)
        if holder is not None:
            goal = self.cap_over_goal(holder, self.tool_z_axis(poses.CAP_STORE_HOLDER))
            print(f'Over-holder goal from the measured holder {np.round(holder, 1)}: {np.round(goal, 1)} '
                  f'(saved pose position {np.round(target[:3], 1)}).', flush=True)
            target = [float(v) for v in goal] + list(target[3:6])
        else:
            print('No holder measurement in this run; using the saved cap holder position.', flush=True)
        target = list(target[:3]) + self.tilt_only_orientation(current, self.tool_z_axis(poses.CAP_STORE_HOLDER))
        distance = float(np.linalg.norm(np.array(target[:3]) - np.array(current[:3])))
        if distance > CAP_STORE_OVER_MAX_MM:
            raise RuntimeError(
                f'The cap is {distance:.0f} mm from the cap holder pose (limit {CAP_STORE_OVER_MAX_MM:g}); '
                'the alignment looks wrong. Not moving over the holder.'
            )
        self.mark_target(np.array(target[:3]), 'over')
        tilted = list(current[:3]) + list(target[3:6])
        print(f'Matching the cap holder tilt in place: {format_pose(tilted)}', flush=True)
        self.move_to_pose_by_joints(tilted, self.get_current_joint_positions())
        self._wait(CAP_SERVO_SETTLE_TIME)
        now = self.get_current_cartesian_position()
        rotation = cv.zyz_pose_to_matrix(now)[:3, :3]
        step = rotation.T @ (np.array(target[:3]) - np.array(now[:3]))  # 기울기를 맞춘 툴 좌표계의 증분
        print(f'Going in over the holder: tool x {step[0]:+.1f} y {step[1]:+.1f} z {step[2]:+.1f} mm '
              f'to {format_pose(target)}', flush=True)
        if self.move_tool_watching_force(
            [float(step[0]), float(step[1]), float(step[2]), 0.0, 0.0, 0.0],
            CAP_STORE_OVER_VELOCITY,
            CAP_STORE_OVER_ACCELERATION,
            CAP_STORE_CONTACT_FORCE_N,
        ):
            raise RuntimeError('Unexpected contact while moving the cap over the cap holder.')

    @staticmethod
    def cap_over_goal(holder_base, holder_tool_z) -> np.ndarray:
        """Cap-end goal over the measured holder: the aim point carried CAP_STORE_OVER_DEPTH_MM into the holder."""
        # 높이는 거치대 중심 + CAP_STORE_END_RAISE_MM 로 고정하고, 들어가는 방향은 거치대 툴 z 의 수평 성분만 쓴다.
        direction = np.array([holder_tool_z[0], holder_tool_z[1], 0.0], dtype=float)
        direction /= np.linalg.norm(direction)
        aim = np.asarray(holder_base, dtype=float) + [CAP_STORE_BASE_X_OFFSET_MM, 0.0, CAP_STORE_END_RAISE_MM]
        return aim + direction * CAP_STORE_OVER_DEPTH_MM

    @staticmethod
    def tilt_only_orientation(pose, tool_z) -> list:
        """The orientation (A, B, C) of pose turned by the smallest rotation that points its tool z along tool_z."""
        from robo_shot_bridge import cap_vision as cv

        matrix = cv.zyz_pose_to_matrix(pose)
        z_now, z_goal = matrix[:3, 2], np.asarray(tool_z, dtype=float) / np.linalg.norm(tool_z)
        axis = np.cross(z_now, z_goal)
        sine, cosine = float(np.linalg.norm(axis)), float(z_now @ z_goal)
        if sine > 1e-9:
            k = axis / sine
            skew = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
            matrix[:3, :3] = (np.eye(3) + sine * skew + (1.0 - cosine) * skew @ skew) @ matrix[:3, :3]
        return list(cv.matrix_to_zyz_pose(matrix)[3:6])

    def check_cap_on_holder(self) -> bool:
        """Return whether the wrist camera sees the cap hanging on the holder (fuel_cap_on_holder)."""
        found, frames, best = self.cap_vision.count_class(CAP_STORE_VERIFY_CLASS, CAP_STORE_VERIFY_CONF)
        print(f'{CAP_STORE_VERIFY_CLASS}: seen in {found}/{frames} frames (best confidence {best:.2f})', flush=True)
        return found >= (frames + 1) // 2

    def push_cap_to_cover(self) -> None:
        """Push the cap in along the tool z under compliance until it lightly touches the fuel door cover."""
        print(f'Pushing the cap in under compliance (up to {CAP_STORE_PUSH_MAX_MM:g} mm, '
              f'stop at {CAP_STORE_PUSH_FORCE_N:g} N against the push).', flush=True)
        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            contacted = self.push_until_opposing_force(  # 미는 반대쪽 힘만 본다
                CAP_STORE_PUSH_MAX_MM,
                CAP_STORE_PUSH_VELOCITY,
                CAP_STORE_PUSH_ACCELERATION,
                CAP_STORE_PUSH_FORCE_N,
            )
        except BaseException:
            self.stop_motion()
            raise
        finally:
            self.release_compliance()
        if not contacted:
            raise RuntimeError(f'Cap did not touch the fuel door cover within {CAP_STORE_PUSH_MAX_MM:g} mm.')
        print('Cap touches the fuel door cover; stopped.', flush=True)

    def release_cap_and_retreat(self) -> None:
        """Open the gripper, switch back to GRIPPER_TCP, back off along the tool -z, then return to COVER_START."""
        self.grip_open()
        if CAP_GRIP_CHECK_ENABLED:
            # 아직 쥐고 있으면 물러나지 않는다 (캡과 거치대를 끌고 나온다)
            _, state = self.check_grip(0.0)
            print(f'Cap release check: {state.describe()}', flush=True)
            if state.grip_detected or state.busy:
                raise RuntimeError(f'Cap release not confirmed ({state.describe()}); not backing away.')
        self.set_tcp(GRIPPER_TCP)
        print(f'Cap released; TCP switched back to {GRIPPER_TCP!r}. Backing off -z {CAP_STORE_RETREAT_MM:g} mm.',
              flush=True)
        before = self.get_current_cartesian_position()
        self.move_tool_relative_position(
            [0.0, 0.0, -CAP_STORE_RETREAT_MM, 0.0, 0.0, 0.0],
            CAP_STORE_RETREAT_VELOCITY,
            CAP_STORE_RETREAT_ACCELERATION,
        )
        # 닿지 않는 목표는 컨트롤러가 거부해도 movel 이 성공으로 돌아온다. 실제로 물러났는지 확인한 뒤에만 관절 이동한다.
        moved = math.dist(before[:3], self.get_current_cartesian_position()[:3])
        if moved < CAP_STORE_RETREAT_MM - CAP_STORE_RETREAT_TOLERANCE_MM:
            raise RuntimeError(
                f'Backing off did not happen (moved {moved:.0f} of {CAP_STORE_RETREAT_MM:g} mm; '
                'the target may be unreachable). Not returning to COVER_START.'
            )
        if getattr(self, 'cap_vision', None) is None:
            print('No camera connected; skipping the cap-on-holder check.', flush=True)
            self.return_to_cover_start()
            return
        print('Turning the tool 180 deg where it is to look at the cap holder.', flush=True)
        self.flip_wrist_180()  # J6 를 0° 쪽으로 180° (후퇴 자리의 J6 가 약 -174° 라 반대로 돌면 한계 근처)
        on_holder = self.check_cap_on_holder()
        self.return_to_cover_start()
        if not on_holder:
            raise RuntimeError(f'The cap was not seen on the holder ({CAP_STORE_VERIFY_CLASS}); check it by eye.')
        print('Cap is on the holder.', flush=True)

    # ===== 주유건 잡기 (원본 wrist_nozzle_pick.py) =====
    def pump_pick(self) -> None:
        """Pick the fuel nozzle off its holder (original pick steps 1-5), then switch to the Pump TCP and weight."""
        # 그리퍼 TCP 로 잡고 들어 올린 뒤, 폭으로 잡은 것을 확인했을 때만 TCP 를 Pump 로 바꿉니다 (원본 넣기 1단계).
        self.ensure_gripper_tcp()
        self._pump_pick_motion()
        self.pump_pick_tcp()

    def _pump_pick_motion(self) -> None:
        """Original pick steps 1-5 (step 4 is skipped with NOZZLE_PICK_DRY_RUN)."""
        self.pump_pick_ready()
        self.pump_pick_look()
        self.pump_pick_refine()
        if not NOZZLE_PICK_DRY_RUN:
            self.pump_pick_grip()
        self.pump_pick_lift()

    def pump_pick_ready(self) -> None:
        """pick 1: open the gripper to 35 mm and go to the ready joints."""
        self.ensure_gripper_tcp()
        width = self.nozzle_gripper_width()
        if width is not None and NOZZLE_PICK_HOLD_MIN_MM < width < NOZZLE_PICK_OPEN_MM + 5:
            print(f'The gripper may be holding something (width {width:.1f} mm); opening anyway.', flush=True)
        self.nozzle_gripper_move(NOZZLE_PICK_OPEN_MM, 1.0)
        self.move_joints(list(NOZZLE_HOME_J), NOZZLE_PICK_VELOCITY, NOZZLE_PICK_ACCELERATION)
        ori = [float(v) for v in NOZZLE_PICK_GRASP_EXAMPLE[3:]]
        z = float(NOZZLE_PICK_GRASP_EXAMPLE[2])
        self.nozzle_pick = {'ori': ori, 'zg': z, 'xy': None, 'top0': None,
                            'look': [NOZZLE_PICK_GRASP_EXAMPLE[0], NOZZLE_PICK_GRASP_EXAMPLE[1], z + NOZZLE_PICK_LOOK_UP, *ori]}
        print(f'Gripper {NOZZLE_PICK_OPEN_MM:g} mm open, at the ready joints.', flush=True)

    def _require_pick(self, need_xy: bool = True) -> dict:
        state = getattr(self, 'nozzle_pick', None)
        if state is None or (need_xy and state['xy'] is None):
            raise RuntimeError('No nozzle-handle measurement; run pump_pick_ready / pump_pick_look first.')
        return state

    def _pick_at(self, z: float) -> list:
        """The handle position (vision) plus GRASP_DX/DY at TCP height z, in the example grasp orientation."""
        state = self._require_pick()
        return [state['xy'][0] + NOZZLE_PICK_GRASP_DX_MM, state['xy'][1] + NOZZLE_PICK_GRASP_DY_MM, z, *state['ori']]

    def _pick_set_zg(self, top_z: float) -> None:
        """Handle top height -> grasp TCP height = top - GRIP_DEPTH + TIP_SHORT (at least Z_MIN)."""
        state = self._require_pick(need_xy=False)
        if NOZZLE_PICK_GRASP_Z_TCP is not None:
            state['zg'] = float(NOZZLE_PICK_GRASP_Z_TCP)
            print(f'Grasp TCP z {state["zg"]:.0f} (fixed; camera height {top_z:.0f} only for reference)', flush=True)
            return
        state['zg'] = max(float(top_z) - NOZZLE_PICK_GRIP_DEPTH_MM + NOZZLE_PICK_TIP_SHORT_MM, NOZZLE_PICK_Z_MIN_MM)
        print(f'Handle top z {top_z:.0f} -> grasp TCP z {state["zg"]:.0f} '
              f'(fingertip z {state["zg"] - NOZZLE_PICK_TIP_SHORT_MM:.0f})', flush=True)

    def pump_pick_look(self) -> None:
        """pick 2: go to the look pose (example grasp pose + 100 mm) and find the nozzle handle."""
        self._require_nozzle_vision()
        state = self._require_pick(need_xy=False)
        self.move_task_position(state['look'], NOZZLE_PICK_VELOCITY, NOZZLE_PICK_ACCELERATION)
        point, message = self._pick_look_grip()
        if point is None:
            raise RuntimeError(message)
        far = float(np.hypot(point[0] - NOZZLE_PICK_GRASP_EXAMPLE[0], point[1] - NOZZLE_PICK_GRASP_EXAMPLE[1]))
        if far > NOZZLE_PICK_FAR_LIMIT_MM:
            raise RuntimeError(f'The handle is {far:.0f} mm from the example position (> {NOZZLE_PICK_FAR_LIMIT_MM:g}).')
        state['xy'], state['top0'] = [float(point[0]), float(point[1])], float(point[2])
        self._pick_set_zg(point[2])
        print(f'{message}; {far:.0f} mm from the example position.', flush=True)

    def pump_pick_refine(self) -> None:
        """pick 3: open to 35 mm, go 30 mm above the grasp height, look again (open) and correct x, y and height."""
        state = self._require_pick()
        self.nozzle_gripper_move(NOZZLE_PICK_OPEN_MM, 1.0)
        self.move_task_position(self._pick_at(state['zg'] + NOZZLE_PICK_APPROACH_MM),
                                NOZZLE_PICK_VELOCITY, NOZZLE_PICK_ACCELERATION)
        point, message = self._pick_look_grip()
        if point is None:
            print(f'{message}; not seen 30 mm above with the gripper open, keeping the first position.', flush=True)
            return
        moved = float(np.hypot(point[0] - state['xy'][0], point[1] - state['xy'][1]))
        if moved > NOZZLE_PICK_NEAR_FIX_MAX_MM:
            raise RuntimeError(f'Seen 30 mm above, the handle is {moved:.0f} mm off (> {NOZZLE_PICK_NEAR_FIX_MAX_MM:g}).')
        rise = float(point[2]) - (state['top0'] if state['top0'] is not None else float(point[2]))
        if NOZZLE_PICK_GRASP_Z_TCP is None and abs(rise) > NOZZLE_PICK_HEIGHT_TOL_MM:
            raise RuntimeError(f'The handle height disagrees by {rise:+.0f} mm (look {state["top0"]:.0f} vs 30 mm above '
                               f'{point[2]:.0f}); depth is not trusted. Set NOZZLE_PICK_GRASP_Z_TCP.')
        state['xy'] = [float(point[0]), float(point[1])]
        self._pick_set_zg(point[2])
        self.move_task_position(self._pick_at(state['zg'] + NOZZLE_PICK_APPROACH_MM),
                                NOZZLE_PICK_SLOW_VELOCITY, NOZZLE_PICK_SLOW_ACCELERATION)
        print(f'Corrected {moved:.1f} mm 30 mm above the handle; {message}', flush=True)

    def pump_pick_grip(self) -> None:
        """pick 4: slowly down to the grasp height, close, record the grasp pose, check the width."""
        state = self._require_pick()
        self.move_task_position(self._pick_at(state['zg']), NOZZLE_PICK_SLOW_VELOCITY, NOZZLE_PICK_SLOW_ACCELERATION)
        self.nozzle_gripper_move(0.0, 1.5)
        self._record_grasp_pose('grasp')
        width = self.nozzle_gripper_width()
        if width is None:
            print('Could not read the gripper width; check the grip by eye.', flush=True)
        elif width > NOZZLE_PICK_HOLD_MIN_MM:
            print(f'Gripped (width {width:.1f} mm: not fully closed = holding the handle).', flush=True)
        else:
            print(f'NOT gripped (width {width:.1f} mm: fully closed).', flush=True)

    def pump_pick_lift(self) -> None:
        """pick 5: lift 100 mm, record the lift pose; stop unless the gripper still holds the nozzle."""
        state = self._require_pick()
        self.move_task_position(self._pick_at(state['zg'] + NOZZLE_PICK_LOOK_UP),
                                NOZZLE_PICK_SLOW_VELOCITY * 2, NOZZLE_PICK_SLOW_ACCELERATION * 2)
        self._record_grasp_pose('lift')
        width = self.nozzle_gripper_width()
        if width is None or width <= NOZZLE_PICK_HOLD_MIN_MM:
            raise RuntimeError(f'Lifted, but the nozzle does not seem to be held (width '
                               f'{"unreadable" if width is None else format(width, ".1f") + " mm"}).')
        print(f'Lifted, holding the nozzle (width {width:.1f} mm).', flush=True)

    def pump_pick_tcp(self) -> None:
        """Original insert step 1: TCP Pump + tool Pump_weight (only when held), record the grasp-end pose."""
        self.switch_to_pump_tcp_after_grip()
        self._record_grasp_end(auto=True)

    def _pick_look_grip(self):
        """While still: nozzle_grip box center (median of 5 frames) and the box top depth -> base point, message."""
        self._wait(0.5)
        pairs = self.cap_vision._fresh_frames_with_depth(NOZZLE_FRAMES)
        centers, last_box = [], None
        for frame, _ in pairs:
            grips = [b for b in self.cap_vision.analyze(frame, detect_conf=NOZZLE_PICK_GRIP_CONF).boxes
                     if b[4] == 'nozzle_grip' and b[5] >= NOZZLE_PICK_GRIP_CONF]
            if grips:
                box = max(grips, key=lambda b: b[5])[:4]
                centers.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2))
                last_box = box
        if not centers:  # 5프레임 중 1번만 잡혀도 진행 (2026-12-04 사용자 요청, 이전: 3번 이상)
            return None, f'Nozzle handle (nozzle_grip) not found (0/{NOZZLE_FRAMES})'
        u, v = np.median(np.array(centers), axis=0)
        depth = self._box_top_depth(pairs[-1][1], last_box)
        if depth is None:
            return None, 'Not enough depth on the handle (under 25% valid in the box)'
        point = self._nozzle_pixel_to_base(int(u), int(v), depth)
        print(f'Handle pixel ({u:.0f},{v:.0f}) depth {depth:.0f} mm -> base {np.round(point, 1)}', flush=True)
        return point, f'handle base ({point[0]:.0f}, {point[1]:.0f}, {point[2]:.0f}) mm'

    @staticmethod
    def _box_top_depth(depth, box):
        """The nearest 15% of the depth inside the inner 60% of the box = distance to the handle top (mm)."""
        if depth is None or box is None:
            return None
        x1, y1, x2, y2 = box
        w, h = x2 - x1, y2 - y1
        patch = depth[int(y1 + .2 * h):int(y2 - .2 * h) + 1, int(x1 + .2 * w):int(x2 - .2 * w) + 1].astype(np.float32)
        valid = patch[(patch > 100) & (patch < 1500)]
        if valid.size < 10 or valid.size < 0.25 * patch.size:
            return None
        top = float(np.percentile(valid, 15))
        print(f'  handle box depth: valid {valid.size / patch.size:.0%}, nearest 15% {top:.0f} mm, '
              f'median {np.median(valid):.0f} mm, max {valid.max():.0f} mm', flush=True)
        return top

    def _record_grasp_pose(self, kind: str) -> None:
        """kind 'grasp' / 'lift': save joints + posx (GripperDA TCP); lift also goes to the grasp-end file."""
        try:
            joints = [round(float(v), 2) for v in self.get_current_joint_positions()]
            pose = [round(float(v), 2) for v in self.get_current_cartesian_position()]
            try:
                data = json.loads(NOZZLE_GRASP_POSE_FILE.read_text())
            except (OSError, ValueError):
                data = {}
            if kind == 'grasp':
                data = {}  # 새로 잡으면 이전 기록은 버린다
            data.update({f'{kind}_j': joints, f'{kind}_x': pose, 'tcp': GRIPPER_TCP,
                         f'{kind}_time': time.strftime('%Y-%m-%d %H:%M:%S')})
            NOZZLE_POSE_DIR.mkdir(parents=True, exist_ok=True)
            NOZZLE_GRASP_POSE_FILE.write_text(json.dumps(data, ensure_ascii=False))
            if kind == 'lift':
                NOZZLE_GRASP_END_FILE.write_text(json.dumps({'joints': joints}))
            print(f'  {kind} pose saved: joints {joints}, posx {pose}', flush=True)
        except (OSError, RuntimeError) as error:
            print(f'Could not save the {kind} pose: {error}', flush=True)

    # ===== 공통: 그리퍼(원본 onrobot.RG 와 같은 레지스터), 카메라(원본 보정) =====
    def nozzle_gripper_move(self, width_mm: float, wait_s: float) -> None:
        """Original RG.move_gripper(width*10) / close_gripper(): force 40 N, then wait."""
        self.rg2.move(width_mm, NOZZLE_GRIPPER_FORCE_N)
        self._wait(wait_s)

    def nozzle_gripper_width(self):
        """Original RG.get_width() (register 267, without the fingertip offset); None when it cannot be read."""
        try:
            return float(self.rg2.read().width_without_offset_mm)
        except RuntimeError as error:
            print(f'Could not read the gripper width: {error}', flush=True)
            return None

    def _require_nozzle_vision(self) -> None:
        if self.cap_vision is None:
            raise NotImplementedError('Nozzle vision is not connected (cap_vision is None).')

    def _nozzle_boxes(self, frame):
        """Detection boxes (x1, y1, x2, y2, name, conf) at the original confidence 0.4 (wrist_yolo11s_v12)."""
        return [b for b in self.cap_vision.analyze(frame).boxes if b[5] >= NOZZLE_CONF]

    def nozzle_camera(self) -> np.ndarray:
        """base -> camera 4x4 with the original calibration: flange -> gripper TCP (240 mm) -> T_gripper2camera.npy."""
        from robo_shot_bridge import cap_vision as cv

        if getattr(self, '_nozzle_t_g2c', None) is None:
            self._nozzle_t_g2c = load_nozzle_camera()
        tcp = np.eye(4)
        tcp[2, 3] = NOZZLE_CAMERA_TCP_Z_MM
        return cv.zyz_pose_to_matrix(self.get_current_tool_flange_position()) @ tcp @ self._nozzle_t_g2c

    def _nozzle_pixel_to_base(self, u, v, depth_mm) -> np.ndarray:
        fx, fy, ppx, ppy = self.cap_vision.intrinsics()
        x, y = (u - ppx) * depth_mm / fx, (v - ppy) * depth_mm / fy
        return (self.nozzle_camera() @ np.array([x, y, depth_mm, 1.0]))[:3]

    def _nozzle_project(self, point):
        """Base point -> current image pixel; None behind the camera (< 50 mm)."""
        fx, fy, ppx, ppy = self.cap_vision.intrinsics()
        pc = np.linalg.inv(self.nozzle_camera()) @ np.array([*point, 1.0])
        if pc[2] < 50:
            return None
        return fx * pc[0] / pc[2] + ppx, fy * pc[1] / pc[2] + ppy

    def _nozzle_sam_mask(self, image, box):
        """SAM mask (0/1) for a YOLO box; None on failure or when the SAM file is not there (original fallback)."""
        if not NOZZLE_USE_SAM:
            return None
        try:
            if getattr(self, '_nozzle_sam', None) is None:
                from robo_shot_bridge import cap_vision as cv

                folder = cv.find_model_dir()
                path = None if folder is None else folder / NOZZLE_SAM_FILE
                if path is None or not path.is_file():  # 없는 이름을 넘기면 ultralytics 가 내려받으려 한다
                    if not getattr(self, '_nozzle_sam_warned', False):
                        print(f'SAM file {NOZZLE_SAM_FILE} not in app/wrist/models; using YOLO box centers.', flush=True)
                        self._nozzle_sam_warned = True
                    return None
                from ultralytics import SAM

                self._nozzle_sam = SAM(str(path))
            result = self._nozzle_sam(image, bboxes=[list(map(float, box))], verbose=False)[0]
            return result.masks.data[0].cpu().numpy().astype(np.uint8)
        except Exception as error:  # noqa: BLE001 - 원본처럼 SAM 이 실패하면 박스 기준으로 간다
            print(f'SAM failed: {str(error)[:60]}', flush=True)
            return None

    # ===== 주유건 넣기 (원본 wrist_nozzle_insert.py) =====
    def pump_fuel(self) -> None:
        """Original insert steps 0 and 2-5: back to the grasp-end pose, start pose + inlet, MID, APPROACH, push in."""
        # 노즐이 꽂힌 채로 끝난다 (주유 뒤 pump_store 가 6·7단계로 뺀다). TCP 는 Pump 여야 한다 (pump_pick 이 바꿈).
        self.require_pump_tcp()
        self._require_nozzle_vision()
        self.pump_fuel_return()
        self.pump_fuel_start()
        self.pump_fuel_mid()
        self.pump_fuel_approach()
        if NOZZLE_DRY_RUN:
            raise RuntimeError(f'NOZZLE_DRY_RUN: stopped {NOZZLE_APPROACH_MM:g} mm in front of the inlet; '
                               'run pump_withdraw to go back.')
        self.pump_fuel_insert()

    def _fuel(self) -> dict:
        state = getattr(self, 'nozzle_fuel', None)
        if state is None:
            state = self.nozzle_fuel = {'P': None, 'n': None, 'ori': None, 'start': None, 'off': np.zeros(3),
                                        'ins_start': None}
        return state

    def _require_inlet(self) -> dict:
        state = self._fuel()
        if state['P'] is None or state['ori'] is None:
            raise RuntimeError('Inlet position unknown; run pump_fuel_start first.')
        return state

    def _fuel_at(self, distance: float) -> list:
        """distance mm out from the inlet center along its normal (toward the robot), in the start orientation."""
        state = self._require_inlet()
        return [*[float(v) for v in state['P'] + state['off'] + state['n'] * distance], *state['ori']]

    def _nozzle_check(self, target, min_z: float = NOZZLE_MIN_Z_MM) -> None:
        current = self.get_current_cartesian_position()
        jump = float(np.linalg.norm(np.array(target[:3], dtype=float) - np.array(current[:3])))
        if target[2] < min_z or jump > NOZZLE_MAX_JUMP_MM:
            raise RuntimeError(f'Safety check failed: target z {target[2]:.0f} (min {min_z:g}), '
                               f'move {jump:.0f} mm (max {NOZZLE_MAX_JUMP_MM:g}); not moving.')

    def _nozzle_move(self, pose, velocity, acceleration, min_z: float = NOZZLE_MIN_Z_MM) -> None:
        pose = [float(v) for v in pose]
        self._nozzle_check(pose, min_z)
        self.move_task_position(pose, velocity, acceleration)

    def _nozzle_move_j(self, pose, velocity, acceleration) -> None:
        """Joint move to the IK solution in the current solution space (orientation changes reject movel)."""
        from DSR_ROBOT2 import get_current_solution_space

        pose = [float(v) for v in pose]
        self._nozzle_check(pose)
        joints = self.inverse_kinematics(pose, get_current_solution_space())
        print(f'  joint move -> {np.round(joints, 1)}', flush=True)
        if abs(joints[2]) > 133.0:
            raise RuntimeError(f'J3 {joints[2]:.1f} deg is near the limit (+-135); not moving.')
        self.move_joints(joints, velocity, acceleration)

    def _nozzle_move_auto(self, pose, velocity, acceleration) -> None:
        """Joint move when the orientation differs by more than 1 deg, else a straight move."""
        current = self.get_current_cartesian_position()
        if max(abs(float(pose[i]) - current[i]) for i in (3, 4, 5)) > 1.0:
            self._nozzle_move_j(pose, velocity, acceleration)
        else:
            self._nozzle_move(pose, velocity, acceleration)

    def _load_grasp_end(self) -> list:
        try:
            joints = json.loads(NOZZLE_GRASP_END_FILE.read_text())['joints']
            if len(joints) == 6:
                return [float(v) for v in joints]
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return list(NOZZLE_GRASP_END_J)

    def _record_grasp_end(self, auto: bool = False) -> None:
        """Save the current joints as the grasp-end pose (auto: only when far from the inlet start candidates)."""
        current = np.array(self.get_current_joint_positions(), dtype=float)
        if auto and min(float(np.abs(current - np.array(q)).max()) for q in poses.PUMP_START_J_CANDIDATES) \
                <= NOZZLE_GRASP_FAR_DEG:
            return
        try:
            NOZZLE_POSE_DIR.mkdir(parents=True, exist_ok=True)
            NOZZLE_GRASP_END_FILE.write_text(json.dumps({'joints': [round(float(v), 2) for v in current]}))
            print(f'Grasp-end pose saved: {np.round(current, 1).tolist()}', flush=True)
        except OSError as error:
            print(f'Could not save the grasp-end pose: {error}', flush=True)

    def _retreat_and_rise(self, back_direction, velocity, acceleration, min_z: float) -> None:
        """When the tool looks sideways: straight back NOZZLE_RETREAT_MM, then up NOZZLE_RISE_MM (z <= RISE_MAX_Z)."""
        current = self.get_current_cartesian_position()
        tool_z = self.tool_z_axis(current)
        if abs(float(tool_z[2])) >= 0.7:  # 아래를 보면(홈·잡은 자세 근처) 뒤 = 위라 닿지 않음 → 건너뜀
            print('Tool looks down; skipping the retreat and rise.', flush=True)
            return
        if NOZZLE_RETREAT_MM > 0:
            back = np.asarray(back_direction if back_direction is not None else -tool_z, dtype=float)
            back = back / np.linalg.norm(back)
            print(f'Backing straight off {NOZZLE_RETREAT_MM:g} mm first.', flush=True)
            self._nozzle_move([*(np.array(current[:3]) + back * NOZZLE_RETREAT_MM), *current[3:6]],
                              velocity, acceleration, min_z)
        if NOZZLE_RISE_MM > 0:
            current = self.get_current_cartesian_position()
            up = min(NOZZLE_RISE_MM, max(0.0, NOZZLE_RISE_MAX_Z_MM - current[2]))
            if up > 1.0:
                print(f'Rising {up:.0f} mm (z {current[2]:.0f} -> {current[2] + up:.0f}).', flush=True)
                self._nozzle_move([current[0], current[1], current[2] + up, *current[3:6]], velocity, acceleration, min_z)
            else:
                print(f'Not rising (z {current[2]:.0f} is already near {NOZZLE_RISE_MAX_Z_MM:g}).', flush=True)

    def pump_fuel_return(self) -> None:
        """insert 0: back to the recorded grasp-end pose (back off and rise first); nothing when already there."""
        target = self._load_grasp_end()
        current = self.get_current_joint_positions()
        change = float(np.abs(np.array(target) - np.array(current)).sum())
        if change < NOZZLE_GRASP_NEAR_DEG:
            print(f'Already near the grasp-end pose (joint sum {change:.1f} deg); not moving.', flush=True)
            return
        state = self._fuel()
        self._retreat_and_rise(state['n'], NOZZLE_RETREAT_VELOCITY, NOZZLE_RETREAT_ACCELERATION, NOZZLE_MIN_Z_MM)
        print(f'Joint move to the grasp-end pose {np.round(target, 1).tolist()}', flush=True)
        self.move_joints(target, NOZZLE_START_VELOCITY, NOZZLE_START_VELOCITY)

    def pump_fuel_start(self) -> None:
        """insert 2: start joints (via a point behind and above), then find the inlet (plane + center)."""
        self.require_pump_tcp()
        self._require_nozzle_vision()
        current = np.array(self.get_current_joint_positions(), dtype=float)

        def cost(q):
            return float(np.abs(np.array(q) - current).sum())

        target = min(poses.PUMP_START_J_CANDIDATES, key=cost)
        print(f'Start candidates: {[round(cost(q)) for q in poses.PUMP_START_J_CANDIDATES]} deg -> {target} '
              f'(J4 change {abs(target[3] - current[3]):.0f} deg)', flush=True)
        if NOZZLE_VIA_APPROACH and cost(target) > NOZZLE_GRASP_NEAR_DEG:
            self._via_approach(target)
        else:
            self.move_joints(list(target), NOZZLE_START_VELOCITY, NOZZLE_START_VELOCITY)
        state = self.nozzle_fuel = {'P': None, 'n': None, 'ori': None, 'start': None, 'off': np.zeros(3),
                                    'ins_start': None}
        state['start'] = list(self.get_current_cartesian_position())
        state['ori'] = state['start'][3:6]
        self.nozzle_tip = None
        self._nozzle_move_auto(state['start'], NOZZLE_SLOW_VELOCITY * 2, NOZZLE_SLOW_ACCELERATION * 2)
        point, normal, message = self._insert_locate_inlet()
        if point is None:
            raise RuntimeError(message)
        state['P'], state['n'] = point, normal
        if NOZZLE_DEFAULT_NUDGE:
            state['off'] = self._default_offset()
            message += f'; default offset {NOZZLE_DEFAULT_NUDGE!r} ({float(state["off"] @ self.nozzle_camera()[:3, 0]):+.0f} mm right)'
        print(message, flush=True)

    def pump_fuel_mid(self) -> None:
        """insert 3: MID in front of the inlet, measure again (correct up to 15 mm), align the nozzle tip."""
        state = self._require_inlet()
        self._nozzle_move(self._fuel_at(NOZZLE_MID_MM), NOZZLE_VELOCITY, NOZZLE_ACCELERATION)
        self._relocate_inlet('MID')
        if NOZZLE_AUTO_ALIGN:
            self._nozzle_align()
        state['ins_start'] = None

    def pump_fuel_approach(self) -> None:
        """insert 4: APPROACH in front of the inlet, measure again, align the nozzle tip."""
        self._require_inlet()
        self._nozzle_move(self._fuel_at(NOZZLE_APPROACH_MM), NOZZLE_SLOW_VELOCITY * 2, NOZZLE_SLOW_ACCELERATION * 2)
        if NOZZLE_RELOCATE_AT_APPROACH:
            self._relocate_inlet(f'{NOZZLE_APPROACH_MM:g} mm in front')
        if NOZZLE_AUTO_ALIGN:
            self._nozzle_align()
        print(f'At {NOZZLE_APPROACH_MM:g} mm in front of the inlet.', flush=True)

    def _relocate_inlet(self, where: str) -> None:
        state = self._require_inlet()
        point, normal, message = self._insert_locate_inlet()
        if point is None:
            print(f'{message} at {where}; keeping the previous position.', flush=True)
            return
        moved = float(np.linalg.norm(point - state['P']))
        if moved <= NOZZLE_MAX_REFINE_MM:
            state['P'], state['n'] = point, normal
            print(f'Inlet corrected {moved:.1f} mm at {where}; {message}', flush=True)
        else:
            print(f'Inlet seen {moved:.0f} mm away at {where} (> {NOZZLE_MAX_REFINE_MM:g}); not corrected.', flush=True)

    def _nozzle_ik_near(self, pose, reference):
        """The IK solution (spaces 0-7) of pose closest to reference with |J3| <= 133; None if none."""
        best = None
        for space in range(8):
            try:
                joints = self.inverse_kinematics([float(v) for v in pose], space)
            except RuntimeError:
                continue
            if any(abs(v) > 360 for v in joints) or abs(joints[2]) > 133.0:
                continue
            cost = float(np.abs(np.array(joints) - np.array(reference)).sum())
            if best is None or cost < best[0]:
                best = (cost, joints)
        return None if best is None else best[1]

    def _via_approach(self, target_joints) -> None:
        """Joint move to W (behind the start by RETREAT_MM and above by RISE_MM), then straight to the start."""
        from DSR_ROBOT2 import fkin

        start = fkin([float(v) for v in target_joints], self._base_reference)
        start = start[0] if isinstance(start, tuple) else start
        start = [float(v) for v in list(start)[:6]]
        back = -self.tool_z_axis(start)
        waypoint = np.array(start[:3]) + back / np.linalg.norm(back) * NOZZLE_RETREAT_MM + np.array([0.0, 0.0, NOZZLE_RISE_MM])
        waypoint_joints = self._nozzle_ik_near([*waypoint, *start[3:]], target_joints)
        if waypoint_joints is None:
            raise RuntimeError(f'Waypoint W {np.round(waypoint, 0).tolist()} is not reachable; not moving.')
        previous = waypoint_joints
        for fraction in np.linspace(0.1, 1.0, 10):  # W → 시작 위치 직선 사전 검사 (읽기 전용)
            previous = self._nozzle_ik_near([*(waypoint + (np.array(start[:3]) - waypoint) * fraction), *start[3:]],
                                            previous)
            if previous is None:
                raise RuntimeError(f'W -> start line is not reachable at {fraction * 100:.0f}%; not moving.')
        if waypoint[2] < NOZZLE_MIN_Z_MM:
            raise RuntimeError(f'Waypoint z {waypoint[2]:.0f} (min {NOZZLE_MIN_Z_MM:g}); not moving.')
        print(f'Joint move to W {np.round(waypoint, 0).tolist()} (behind {NOZZLE_RETREAT_MM:g}, up {NOZZLE_RISE_MM:g} mm)',
              flush=True)
        self.move_joints(waypoint_joints, NOZZLE_START_VELOCITY, NOZZLE_START_VELOCITY)
        print(f'Straight to the start {np.round(start[:3], 0).tolist()}', flush=True)
        self.move_task_position(start, NOZZLE_DOWN_VELOCITY, NOZZLE_DOWN_ACCELERATION)

    def _insert_locate_inlet(self):
        """Inlet center = the inlet-center ray meeting the plane of the depth ring around the inlet; (P, n, message)."""
        self._wait(0.5)
        pairs = self.cap_vision._fresh_frames_with_depth(NOZZLE_FRAMES)
        boxes, frame = [], None
        for frame, _ in pairs:
            hits = [b for b in self._nozzle_boxes(frame) if b[4] == 'fuel_inlet']
            if hits:
                boxes.append(max(hits, key=lambda b: b[5])[:4])
        if len(boxes) < (NOZZLE_FRAMES + 1) // 2:
            return None, None, f'Open inlet (fuel_inlet) not found ({len(boxes)}/{NOZZLE_FRAMES})'
        x1, y1, x2, y2 = np.median(np.array(boxes), axis=0)
        w, h = x2 - x1, y2 - y1
        cx, cy = self._inlet_center(frame, (x1, y1, x2, y2))
        depth = pairs[-1][1]
        if depth is None:
            return None, None, 'No depth image'
        depth = depth.astype(np.float32)
        fx, fy, ppx, ppy = self.cap_vision.intrinsics()
        transform = self.nozzle_camera()
        uu, vv = np.meshgrid(np.arange(int(cx - 0.9 * w), int(cx + 0.9 * w), 3),
                             np.arange(int(cy - 0.9 * h), int(cy + 0.9 * h), 3))
        uu, vv = uu.ravel(), vv.ravel()
        keep = ~((np.abs(uu - cx) < 0.575 * w) & (np.abs(vv - cy) < 0.575 * h))
        keep &= (vv >= 0) & (vv < depth.shape[0]) & (uu >= 0) & (uu < depth.shape[1])
        uu, vv = uu[keep], vv[keep]
        zz = depth[vv, uu]
        keep = (zz > 100) & (zz < 1500)
        uu, vv, zz = uu[keep], vv[keep], zz[keep]
        if len(zz) < 50:
            return None, None, f'Not enough depth points around the inlet ({len(zz)})'
        keep = np.abs(zz - np.median(zz)) < 60
        uu, vv, zz = uu[keep], vv[keep], zz[keep]
        camera_points = np.column_stack([(uu - ppx) * zz / fx, (vv - ppy) * zz / fy, zz, np.ones_like(zz)])
        points = (transform @ camera_points.T).T[:, :3]
        center = points.mean(0)
        normal = np.linalg.svd(points - center)[2][2]
        camera_position = transform[:3, 3]
        if np.dot(normal, camera_position - center) < 0:
            normal = -normal  # 로봇(카메라) 쪽
        residual = float(np.median(np.abs((points - center) @ normal)))
        ray = transform[:3, :3] @ np.array([(cx - ppx) / fx, (cy - ppy) / fy, 1.0])
        ray /= np.linalg.norm(ray)
        point = camera_position + ray * (np.dot(center - camera_position, normal) / np.dot(ray, normal))
        tilt = float(np.degrees(np.arccos(np.clip(np.dot(-normal, transform[:3, 2]), -1, 1))))
        print(f'Inlet center base {np.round(point, 1)}, normal {np.round(normal, 2)}, residual {residual:.1f} mm, '
              f'{tilt:.0f} deg from the tool z, {len(zz)} points', flush=True)
        if residual > NOZZLE_PLANE_MAX_RESIDUAL_MM:
            return None, None, f'The inlet surround is not flat (residual {residual:.1f} mm)'
        if tilt > NOZZLE_TILT_WARN_DEG:
            print(f'WARNING: the tool z is {tilt:.0f} deg off the inlet normal; the push will be slanted.', flush=True)
        self.mark_target(point, 'inlet')
        return point, normal, f'inlet base ({point[0]:.0f}, {point[1]:.0f}, {point[2]:.0f}) mm, {tilt:.0f} deg'

    def _inlet_center(self, image, box):
        """Inlet center pixel: ellipse center of the SAM mask's convex hull; the box center on any failure."""
        import cv2

        box_center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        if image is None:
            return box_center
        mask = self._nozzle_sam_mask(image, box)
        if mask is None:
            return box_center
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not contours:
            return box_center
        contour = max(contours, key=cv2.contourArea)
        if len(contour) < 20:
            return box_center
        (ex, ey), _, _ = cv2.fitEllipse(cv2.convexHull(contour))
        if np.hypot(ex - box_center[0], ey - box_center[1]) > 0.5 * max(box[2] - box[0], box[3] - box[1]):
            return box_center
        print(f'  inlet circle center ({ex:.0f}, {ey:.0f}), {np.hypot(ex - box_center[0], ey - box_center[1]):.1f} px '
              'from the box center', flush=True)
        return ex, ey

    def _default_offset(self) -> np.ndarray:
        """The target offset that NOZZLE_DEFAULT_NUDGE key presses give (camera directions now)."""
        transform = self.nozzle_camera()
        right, up = transform[:3, 0], -transform[:3, 1]
        directions = {'u': up, 'd': -up, 'j': -right, 'l': right}
        offset = np.zeros(3)
        for key in NOZZLE_DEFAULT_NUDGE:
            if key in directions:
                offset = offset + directions[key] * NOZZLE_NUDGE_MM
        return offset

    def _spout_tip(self, boxes, image):
        """Tip of the nozzle_spout box: the end away from nozzle_grip (SAM mask top 5% farthest points if available)."""
        spouts = [b for b in boxes if b[4] == 'nozzle_spout']
        if not spouts:
            return None
        x1, y1, x2, y2 = max(spouts, key=lambda b: b[5])[:4]
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        grips = [b for b in boxes if b[4] == 'nozzle_grip']
        if not grips:
            return cx, cy
        gx, gy = (grips[0][0] + grips[0][2]) / 2, (grips[0][1] + grips[0][3]) / 2
        if NOZZLE_USE_SAM:
            mask = self._nozzle_sam_mask(image, (x1, y1, x2, y2))
            if mask is not None and mask.sum() > 30:
                ys, xs = np.nonzero(mask)
                d2 = (xs - gx) ** 2 + (ys - gy) ** 2
                far = d2 >= np.percentile(d2, 95)
                return float(xs[far].mean()), float(ys[far].mean())
        ends = [(x1, cy), (x2, cy)] if (x2 - x1) >= (y2 - y1) else [(cx, y1), (cx, y2)]
        return max(ends, key=lambda e: (e[0] - gx) ** 2 + (e[1] - gy) ** 2)

    def _tip_px(self, boxes, image):
        """Nozzle tip pixel: the locked position once stable (TIP_LOCK), else this detection, else the last one."""
        tip = getattr(self, 'nozzle_tip', None)
        if tip is None:
            tip = self.nozzle_tip = {'cache': None, 'lock': None, 'hist': [], 'jumps': 0}
        found = self._spout_tip(boxes, image)
        if NOZZLE_TIP_LOCK and tip['lock'] is not None:
            if found is not None and np.hypot(found[0] - tip['lock'][0], found[1] - tip['lock'][1]) > NOZZLE_TIP_JUMP_PX:
                tip['jumps'] += 1
            return tip['lock']
        if NOZZLE_TIP_LOCK and found is not None:
            tip['hist'] = (tip['hist'] + [found])[-NOZZLE_TIP_LOCK_N:]
            if len(tip['hist']) == NOZZLE_TIP_LOCK_N:
                history = np.array(tip['hist'])
                median = np.median(history, axis=0)
                if float(np.max(np.hypot(*(history - median).T))) <= NOZZLE_TIP_LOCK_SPREAD_PX:
                    tip['lock'], tip['jumps'] = (float(median[0]), float(median[1])), 0
                    print(f'  nozzle tip locked at ({median[0]:.0f}, {median[1]:.0f}) px', flush=True)
                    return tip['lock']
        if found is not None:
            tip['cache'] = found
            return found
        return tip['cache']

    def _prime_tip_lock(self) -> None:
        """Feed up to TIP_LOCK_N frames to the tip lock (the original fed every preview frame to it)."""
        tip = getattr(self, 'nozzle_tip', None)
        if not NOZZLE_TIP_LOCK or (tip is not None and tip['lock'] is not None):
            return
        for frame in self.cap_vision._fresh_frames(NOZZLE_TIP_LOCK_N):
            self._tip_px(self._nozzle_boxes(frame), frame)
            if self.nozzle_tip['lock'] is not None:
                return

    def _tip_error(self, count: int = 3):
        """(sideways move that brings the tip onto the target, tip pixel, error px or mm); None if the tip is unseen."""
        state = self._require_inlet()
        tips = []
        for frame in self.cap_vision._fresh_frames(count):
            found = self._tip_px(self._nozzle_boxes(frame), frame)
            if found is not None:
                tips.append(found)
        if len(tips) < max(1, count - 1):
            return None
        u, v = np.median(np.array(tips), axis=0)
        fx, fy, ppx, ppy = self.cap_vision.intrinsics()
        transform = self.nozzle_camera()
        tcp = self.get_current_cartesian_position()
        depth = float((np.linalg.inv(transform) @ np.array([*tcp[:3], 1.0]))[2])  # TCP 의 카메라 깊이 (끝도 같다고 봄)
        tip = (transform @ np.array([(u - ppx) / fx * depth, (v - ppy) / fy * depth, depth, 1.0]))[:3]
        state['tip3d'] = tip
        tool_z = transform[:3, 2]
        gap = (state['P'] + state['off']) - tip
        axis_error = gap - tool_z * float(np.dot(gap, tool_z))
        state['axis_err'] = float(np.linalg.norm(axis_error))
        if NOZZLE_ALIGN_MODE != 'image':
            return axis_error, (float(u), float(v)), state['axis_err']
        pc = np.linalg.inv(transform) @ np.array([*(state['P'] + state['off']), 1.0])
        if pc[2] < 50:
            return axis_error, (float(u), float(v)), state['axis_err']
        ex = fx * pc[0] / pc[2] + ppx - u
        ey = fy * pc[1] / pc[2] + ppy - v
        step = transform[:3, 0] * (ex * pc[2] / fx) + transform[:3, 1] * (ey * pc[2] / fy)
        return step, (float(u), float(v)), float(np.hypot(ex, ey))

    def _nozzle_align(self) -> bool:
        """Move sideways until the nozzle tip is on the target (up to ALIGN_ITER moves, then one check)."""
        state = self._require_inlet()
        self._prime_tip_lock()
        total = 0.0
        unit, tolerance = ('px', NOZZLE_ALIGN_TOL_PX) if NOZZLE_ALIGN_MODE == 'image' else ('mm', NOZZLE_ALIGN_TOL_MM)
        for attempt in range(NOZZLE_ALIGN_ITER + 1):
            if attempt > 0:
                time.sleep(NOZZLE_ALIGN_SETTLE_S)
            result = self._tip_error()
            if result is None:
                print('Align: nozzle tip (nozzle_spout) not visible; skipping the alignment.', flush=True)
                return False
            step, pixel, error = result
            print(f'  align {attempt + 1}: error {error:.1f} {unit} (axis {state["axis_err"]:.1f} mm), '
                  f'tip ({pixel[0]:.0f}, {pixel[1]:.0f})', flush=True)
            if error <= tolerance:
                print(f'Aligned: {error:.1f} {unit}, axis {state["axis_err"]:.1f} mm, moved {total:.0f} mm.', flush=True)
                return True
            if attempt == NOZZLE_ALIGN_ITER:
                print(f'Align: {error:.1f} {unit} left after {NOZZLE_ALIGN_ITER} moves.', flush=True)
                return False
            step = step * NOZZLE_ALIGN_GAIN
            if np.linalg.norm(step) > NOZZLE_ALIGN_STEP_MM:
                step = step / np.linalg.norm(step) * NOZZLE_ALIGN_STEP_MM
            total += float(np.linalg.norm(step))
            if total > NOZZLE_ALIGN_MAX_MM:
                print(f'Align stopped: {total:.0f} mm > {NOZZLE_ALIGN_MAX_MM:g} mm (check the detection).', flush=True)
                return False
            current = self.get_current_cartesian_position()
            fast = attempt == 0
            self._nozzle_move([*(np.array(current[:3]) + step), *current[3:6]],
                              NOZZLE_VELOCITY if fast else NOZZLE_SLOW_VELOCITY * 2,
                              NOZZLE_ACCELERATION if fast else NOZZLE_SLOW_ACCELERATION * 2)
        return False

    def _nozzle_force(self, count: int) -> np.ndarray:
        """Median of count base-frame force readings (x, y, z)."""
        return np.median(np.array([self.get_tool_force(self._base_reference)[:3] for _ in range(count)], dtype=float),
                         axis=0)

    def _push_watching_axial_force(self, label, start, target, direction, velocity, acceleration, stop_n):
        """Original insert()/descend_with_force() loop: one straight move, stop when the force along direction
        stays at stop_n (after SETTLE_MM and a TARE_S re-zero). Returns (outcome, travelled mm, force, peak, f_ref).

        outcome: 'contact', 'overforce' (NOZZLE_ABORT_FORCE_N from rest), 'finished' or 'not_started'.
        """
        from DSR_ROBOT2 import DR_STATE_IDLE

        rest = self._nozzle_force(7)
        print(f'{label}: rest force {np.round(rest, 2)} N, stop at {stop_n:g} N along the move '
              f'for {NOZZLE_CONFIRM_S * 1000:.0f} ms', flush=True)
        log = ForceLog(label, rest, stop_n, target)
        outcome = 'error'

        def travelled_mm():
            return float(np.dot(np.array(self.get_current_cartesian_position()[:3]) - start, direction))

        self.start_task_position([float(v) for v in target], velocity, acceleration)
        started, began, window, reference, tare_since, over_since, peak, printed = (
            False, time.monotonic(), [], None, None, None, 0.0, 0.0)
        try:
            while True:
                now = time.monotonic()
                travelled = travelled_mm()
                force = np.array(self.get_tool_force(self._base_reference)[:3], dtype=float)
                window = (window + [force])[-NOZZLE_FORCE_WINDOW:]
                median = np.median(np.array(window), axis=0)
                from_rest = float(np.linalg.norm(median - rest))
                if travelled < NOZZLE_SETTLE_MM:
                    phase = 'accel'
                elif reference is None:
                    tare_since = tare_since or now
                    phase = 'tare'
                    if now - tare_since >= NOZZLE_TARE_S and len(window) >= NOZZLE_FORCE_WINDOW:
                        reference = median.copy()
                        print(f'  new zero {np.round(reference - rest, 2)} N (from rest, at {travelled:.0f} mm)',
                              flush=True)
                else:
                    phase = 'detect'
                along = float(np.dot(median - (reference if reference is not None else rest), direction))
                if phase == 'detect':
                    peak = max(peak, abs(along))
                log.add(force, abs(along))
                if now - printed > 0.5:
                    printed = now
                    print(f'  [{phase}] {travelled:.0f} mm, along {along:+.1f} N, from rest {from_rest:.1f} N', flush=True)
                if from_rest > NOZZLE_ABORT_FORCE_N:
                    self.stop_motion()
                    outcome = 'overforce'
                    return outcome, travelled, from_rest, peak, reference
                ready = phase == 'detect' and len(window) >= NOZZLE_FORCE_WINDOW and abs(along) >= stop_n
                over_since = (over_since if over_since is not None else now) if ready else None
                if over_since is not None and now - over_since >= NOZZLE_CONFIRM_S:
                    self.stop_motion()
                    time.sleep(0.4)
                    outcome = 'contact'
                    return outcome, travelled_mm(), along, peak, reference
                status = self._check_motion()
                if status < 0:
                    raise RuntimeError('Could not read the robot motion state.')
                if status != DR_STATE_IDLE:
                    started = True
                elif started or now - began > 3.0:
                    outcome = 'finished' if started else 'not_started'
                    return outcome, travelled, along, peak, reference
        except BaseException:
            self.stop_motion()
            raise
        finally:
            log.close(outcome)

    def pump_fuel_insert(self) -> None:
        """insert 5: push straight from the seen tip toward the inlet center, up to 150 mm, stop at 15 N along it."""
        self.require_pump_tcp()
        state = self._require_inlet()
        self._wait(0.5)
        current = self.get_current_cartesian_position()
        tcp = np.array(current[:3], dtype=float)
        target_point = state['P'] + state['off']
        tip = tcp
        state['tip3d'] = None
        if self._tip_error(3) is not None and state['tip3d'] is not None and np.linalg.norm(state['tip3d'] - tcp) < 60:
            tip = state['tip3d']  # 실제 끝이 TCP 와 다르면 그만큼 보정해서 겨냥
        direction = target_point - tip
        distance = float(np.linalg.norm(direction))
        if distance < 5 or distance > 350:
            raise RuntimeError(f'The inlet target is {distance:.0f} mm away (not 5-350 mm); align and try again.')
        direction /= distance
        state['ins_start'] = list(current)
        reach = NOZZLE_INSERT_MAX_MM
        if direction[2] < -1e-6:
            reach = min(reach, (tcp[2] - (NOZZLE_MIN_Z_MM + 2.0)) / -direction[2])
        if reach < NOZZLE_INSERT_MAX_MM:
            print(f'  floor limit: only {reach:.0f} mm in this direction (z part {direction[2]:+.2f}, TCP z {tcp[2]:.0f})',
                  flush=True)
        if reach < 5:
            raise RuntimeError(f'Only {reach:.0f} mm left above the floor limit; not inserting.')
        target = [*(tcp + direction * reach), *current[3:6]]
        self._nozzle_check(target)
        print(f'Inlet {distance:.0f} mm away, direction {np.round(direction, 3)}, up to {reach:.0f} mm '
              f'at {NOZZLE_PUSH_VELOCITY:g} mm/s', flush=True)
        outcome, travelled, force, peak, reference = self._push_watching_axial_force(
            'nozzle_insert', tcp, target, direction, NOZZLE_PUSH_VELOCITY, NOZZLE_PUSH_ACCELERATION, NOZZLE_STOP_FORCE_N)
        if outcome == 'overforce':
            raise RuntimeError(f'Force too high ({force:.0f} N at {travelled:.0f} mm); stopped. Run pump_withdraw.')
        if outcome == 'not_started':
            raise RuntimeError('The insert move did not start; check the alarm.')
        if outcome == 'finished':
            raise RuntimeError(f'No {NOZZLE_STOP_FORCE_N:g} N after {reach:.0f} mm (peak {peak:.1f} N); '
                               'the insertion is not confirmed. Run pump_withdraw.')
        held = float(np.dot(self._nozzle_force(7) - reference, direction))
        print(f'Stopped: {force:+.1f} N -> {held:+.1f} N after stopping (peak {peak:.1f} N), {travelled:.0f} mm in '
              f'({travelled - distance:+.0f} mm from the inlet center).', flush=True)
        if travelled < NOZZLE_MIN_INSERT_MM:
            raise RuntimeError(f'Stopped after only {travelled:.0f} mm (< {NOZZLE_MIN_INSERT_MM:g}); it may be caught on '
                               'the rim. Run pump_withdraw.')
        print('Nozzle inserted.', flush=True)

    def pump_withdraw(self) -> None:
        """insert 6-7: back to where the push started (or APPROACH in front), then the start pose."""
        self.require_pump_tcp()
        state = self._require_inlet()
        if state['ins_start'] is not None:
            self._nozzle_move(state['ins_start'], NOZZLE_SLOW_VELOCITY, NOZZLE_SLOW_ACCELERATION)
            print('Back to where the push started.', flush=True)
        else:
            self._nozzle_move(self._fuel_at(NOZZLE_APPROACH_MM), NOZZLE_SLOW_VELOCITY, NOZZLE_SLOW_ACCELERATION)
            print(f'Backed off ({NOZZLE_APPROACH_MM:g} mm in front of the inlet).', flush=True)
        state['ins_start'] = None
        self._nozzle_move_auto(state['start'], NOZZLE_VELOCITY, NOZZLE_ACCELERATION)
        print('Back at the start pose.', flush=True)

    # ===== 주유건 거치대에 꽂기 (원본 wrist_nozzle_place.py) =====
    def pump_store(self) -> None:
        """After fueling: pull the nozzle out (insert 6-7), put it back on the holder (place 1-7), then gripper TCP."""
        # Pump TCP 로 시작 → 펌프를 놓고 홈으로 간 뒤, 확인 없이 TCP 를 그리퍼로 바꿉니다.
        self.require_pump_tcp()
        self._pump_store_motion()
        self.switch_to_gripper_tcp_after_release()

    def _pump_store_motion(self) -> None:
        if getattr(self, 'nozzle_fuel', None) is not None and self.nozzle_fuel.get('start') is not None:
            self.pump_withdraw()
        else:
            print('No insertion recorded in this session; skipping the withdraw (insert 6-7).', flush=True)
        self.pump_store_check()
        self.pump_store_go()
        self.pump_store_down()
        self.pump_store_release()
        self.pump_store_up()
        self.pump_store_home()

    def pump_store_check(self) -> None:
        """place 1: Pump TCP, load the grasp record (lift joints + how far it was lifted), show the gripper width."""
        self.require_pump_tcp()
        place = {'joints': list(NOZZLE_GRASP_END_J), 'descend': NOZZLE_PLACE_DESCEND_MM, 'source': 'defaults'}
        try:
            data = json.loads(NOZZLE_GRASP_POSE_FILE.read_text())
            place['joints'] = [float(v) for v in data['lift_j']]
            place['descend'] = float(data['lift_x'][2]) - float(data['grasp_x'][2])  # 들어 올린 높이 = 내려갈 거리
            place['source'] = f'{NOZZLE_GRASP_POSE_FILE.name} (gripped {data.get("grasp_time", "?")})'
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            try:
                place['joints'] = [float(v) for v in json.loads(NOZZLE_GRASP_END_FILE.read_text())['joints']]
                place['source'] = f'{NOZZLE_GRASP_END_FILE.name} (descend is the default)'
            except (OSError, ValueError, KeyError, TypeError):
                pass
        self.nozzle_place = place
        width = self.nozzle_gripper_width()
        held = '' if width is None else f', width {width:.1f} mm ' + (
            '(holding the nozzle)' if width > NOZZLE_PICK_HOLD_MIN_MM else '(WARNING: looks empty)')
        print(f'Place from {place["source"]}: lift joints {np.round(place["joints"], 1).tolist()}, '
              f'descend {place["descend"]:.1f} mm{held}', flush=True)

    def _require_place(self) -> dict:
        place = getattr(self, 'nozzle_place', None)
        if place is None:
            raise RuntimeError('No place record; run pump_store_check first.')
        return place

    def _place_down(self, distance, velocity, acceleration) -> None:
        """Straight down by distance mm in the current orientation (up when negative)."""
        current = self.get_current_cartesian_position()
        self._nozzle_move([current[0], current[1], current[2] - distance, *current[3:6]], velocity, acceleration,
                          NOZZLE_PLACE_MIN_Z_MM)

    def pump_store_go(self) -> None:
        """place 2: back off and rise when the tool looks sideways, then joint move to the lifted grasp pose."""
        place = self._require_place()
        current = np.array(self.get_current_joint_positions(), dtype=float)
        target = np.array(place['joints'])
        if float(np.abs(current - target).max()) <= NOZZLE_PLACE_JOINT_NEAR_DEG:
            print('Already at the lifted grasp pose.', flush=True)
            return
        if float(np.abs(target - current).sum()) < NOZZLE_GRASP_NEAR_DEG:
            print('Already near the lifted grasp pose; not moving.', flush=True)
            return
        self._retreat_and_rise(None, NOZZLE_RETREAT_VELOCITY, NOZZLE_RETREAT_ACCELERATION, NOZZLE_PLACE_MIN_Z_MM)
        print(f'Joint move to the lifted grasp pose {np.round(target, 1).tolist()}', flush=True)
        self.move_joints(list(place['joints']), NOZZLE_START_VELOCITY, NOZZLE_START_VELOCITY)

    def pump_store_down(self) -> None:
        """place 3-4: straight down by the lifted height (the last SLOW_ZONE slowly, or watching the force)."""
        place = self._require_place()
        fast = place['descend'] - NOZZLE_PLACE_SLOW_ZONE_MM
        self._place_down(fast, NOZZLE_PLACE_FAST_VELOCITY, NOZZLE_PLACE_FAST_ACCELERATION)
        if NOZZLE_PLACE_DRY_RUN:
            raise RuntimeError(f'NOZZLE_PLACE_DRY_RUN: stopped {NOZZLE_PLACE_SLOW_ZONE_MM:g} mm above the holder.')
        if not NOZZLE_PLACE_USE_FORCE:
            self._place_down(NOZZLE_PLACE_SLOW_ZONE_MM, NOZZLE_PLACE_SLOW_VELOCITY, NOZZLE_PLACE_SLOW_ACCELERATION)
            print(f'Down {place["descend"]:.0f} mm (as far as it was lifted, no force check).', flush=True)
            return
        self._wait(0.5)
        current = self.get_current_cartesian_position()
        total = NOZZLE_PLACE_SLOW_ZONE_MM + 5.0  # 5mm 여유 (더 깊이 들어갈 수 있게)
        target = [current[0], current[1], current[2] - total, *current[3:6]]
        self._nozzle_check(target, NOZZLE_PLACE_MIN_Z_MM)
        outcome, travelled, force, peak, _ = self._push_watching_axial_force(
            'nozzle_place', np.array(current[:3]), target, np.array([0.0, 0.0, -1.0]),
            NOZZLE_PLACE_SLOW_VELOCITY, NOZZLE_PLACE_SLOW_ACCELERATION, NOZZLE_PLACE_SEAT_FORCE_N)
        if outcome == 'overforce':
            raise RuntimeError(f'Force too high ({force:.0f} N); stopped. Do not release; check by eye.')
        if outcome == 'not_started':
            raise RuntimeError('The descend move did not start; check the alarm.')
        if outcome == 'finished':
            print(f'Went the full {total:.0f} mm without {NOZZLE_PLACE_SEAT_FORCE_N:g} N (peak {peak:.1f} N).', flush=True)
        else:
            print(f'Seated: {force:+.1f} N (peak {peak:.1f} N), {travelled:.0f} mm down.', flush=True)

    def pump_store_release(self) -> None:
        """place 5: open the gripper to 35 mm (the nozzle is left on the holder)."""
        before = self.nozzle_gripper_width()
        self.nozzle_gripper_move(NOZZLE_PLACE_OPEN_MM, 1.0)
        after = self.nozzle_gripper_width()
        print(f'Gripper opened to {NOZZLE_PLACE_OPEN_MM:g} mm (width {before} -> {after} mm); nozzle released.', flush=True)

    def pump_store_up(self) -> None:
        """place 6: straight up LIFT_MM with the gripper open."""
        self._place_down(-NOZZLE_PLACE_LIFT_MM, NOZZLE_PLACE_FAST_VELOCITY, NOZZLE_PLACE_FAST_ACCELERATION)
        print(f'Up {NOZZLE_PLACE_LIFT_MM:g} mm (gripper open).', flush=True)

    def pump_store_home(self) -> None:
        """place 7: go home with the gripper left open."""
        # 그리퍼를 닫지 않는다: 빈 채로 끝까지 닫으면 RG2 grip detected 가 켜져 다음 cap_pick 이
        # '빈 그리퍼가 아님'으로 멈췄다 (2026-12-03).
        print(f'Gripper left open (width {self.nozzle_gripper_width()} mm); going home.', flush=True)
        self.move_joints(list(NOZZLE_HOME_J), NOZZLE_PLACE_HOME_VELOCITY, NOZZLE_PLACE_HOME_VELOCITY)
        self.nozzle_place = None

    def base_to_camera(self) -> np.ndarray:
        from robo_shot_bridge import cap_vision as cv

        return (cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
                @ self.cap_vision.flange_to_camera_pose())

    def locate_inlet(self, required: bool = True):
        """(inlet center, outward normal) in the base frame; None on failure when not required."""
        self._wait(COVER_SETTLE_TIME)
        try:
            view = self.cap_vision.measure_inlet_3d()
            if view.residual_mm > NOZZLE_PLANE_MAX_RESIDUAL_MM:
                raise RuntimeError(f'The area around the inlet is not flat (residual {view.residual_mm:.1f} mm).')
        except RuntimeError as error:  # CapVisionError 포함
            if required:
                raise
            print(f'{error}; keeping the previous inlet position.', flush=True)
            return None
        transform = self.base_to_camera()
        point = (transform @ np.append(view.center, 1.0))[:3]
        normal = transform[:3, :3] @ view.normal
        normal /= np.linalg.norm(normal)
        print(f'Inlet center {np.round(point, 1)}, normal {np.round(normal, 2)}, '
              f'residual {view.residual_mm:.1f} mm ({view.points} points)', flush=True)
        self.mark_target(point, 'inlet')
        return point, normal

    def cap_pick(self) -> None:
        """Pick the stored fuel-door cap off the holder and carry it to the taught end pose."""
        # 시작 조건: 빈 그리퍼, 캡이 거치대에 있음. 티칭 파일(holder_dots --teach-pick)이 있어야 한다.
        self.cap_pick_approach()
        self.cap_pick_grip()
        self.cap_pick_carry()

    def cap_pick_approach(self) -> None:
        """cap_pick part 1: taught view, measure the holder, open to 15 mm, move to the shifted 'pre' pose."""
        from robo_shot_bridge import dot_vision as dv

        if self.cap_vision is None:
            raise NotImplementedError('Cap holder vision is not connected (cap_vision is None).')
        if not dv.TEACH_PICK_FILE.exists():
            raise NotImplementedError(f'No teach record ({dv.TEACH_PICK_FILE}); run holder_dots --teach-pick.')
        record = json.loads(dv.TEACH_PICK_FILE.read_text())
        keys = [key for key, _ in dv.TEACH_PICK_POSES]
        taught = {key: np.array(record[key], dtype=float) for key in ['view'] + keys}
        taught_holder = (record['holder']['middle'], record['holder']['angle_deg'])
        self.cap_pick_poses = None
        self.clear_markers()
        _, state = self.check_grip(0.0)
        if state.grip_detected or state.safety_error:
            raise RuntimeError(f'cap_pick needs an empty, healthy gripper ({state.describe()}).')
        # 빈 그리퍼가 확인됐으니 지금 TCP(GripperCap·Pump 등)와 상관없이 그리퍼 TCP 로 바꾼다
        current = self.get_current_tcp_name()
        if current != GRIPPER_TCP:
            print(f'Gripper is empty; TCP {current or "(not selected)"} -> {GRIPPER_TCP!r}.', flush=True)
        self.set_tcp(GRIPPER_TCP)
        # 디지털 출력은 '닫힘'으로 두고 폭은 통신 명령으로만 바꾼다 (열림 신호를 보내면 끝까지 벌어진다)
        self.force_grip_closed()
        self.return_to_cover_start(CAP_PICK_SPEED_SCALE)
        self.move_to_cap_store_view(CAP_PICK_SPEED_SCALE)
        view = self.pose_for_flange(taught['view'], GRIPPER_TCP_Z_MM)
        print(f'Moving to the taught view pose: {format_pose(view)}', flush=True)
        self.move_to_pose_by_joints(view, self.get_current_joint_positions(), CAP_PICK_SPEED_SCALE)
        self.cap_pick_teach = (taught, taught_holder)
        self._cap_pick_measure_and_go_pre()

    def _cap_pick_measure_and_go_pre(self) -> None:
        """From the taught view pose: measure the holder and move to the shifted 'pre' pose."""
        from robo_shot_bridge import dot_vision as dv

        taught, taught_holder = self.cap_pick_teach
        keys = [key for key, _ in dv.TEACH_PICK_POSES]
        self.cap_pick_poses = None
        self._wait(CAP_SERVO_SETTLE_TIME)
        self.require_flange_at(taught['view'], 'the taught view pose')
        self.require_tf_matches_controller()

        middle, angle = dv.measure_holder(self.cap_vision, DOT_STORE_COUNT)
        shift = np.asarray(middle) - np.asarray(taught_holder[0])
        turn = (angle - taught_holder[1] + 180.0) % 360.0 - 180.0
        print(f'Holder moved since teaching: {np.round(shift, 1)} mm, turned {turn:+.1f} deg.', flush=True)
        if (np.linalg.norm(shift) > DOT_STORE_MAX_SHIFT_MM or abs(shift[2]) > DOT_STORE_MAX_HEIGHT_MM
                or abs(turn) > DOT_STORE_MAX_TURN_DEG):
            raise RuntimeError('The measured holder is too far from the taught one; not moving to it.')
        poses_now = {key: dv.shift_pose(taught[key], taught_holder, (middle, angle)) for key in keys}
        current = self.get_current_joint_positions()
        for key, flange in poses_now.items():
            tcp_z = GRIPPER_TCP_Z_MM if key in ('pre', 'grip') else CAP_TCP_OFFSET[2]
            if self.nearest_joint_solution(self.pose_for_flange(flange, tcp_z), current) is None:
                raise RuntimeError(f'Shifted pose {key!r} is not reachable.')

        self.set_partial_opening()
        self.move_flange_watching_force(poses_now['pre'], GRIPPER_TCP_Z_MM,
                                        DOT_STORE_APPROACH_VELOCITY * CAP_PICK_SPEED_SCALE, 'pre')
        self.cap_pick_poses = dict(poses_now, view=taught['view'])

    def set_partial_opening(self) -> None:
        """Open the empty RG2 to CAP_PICK_OPEN_WIDTH_MM with the Modbus command and verify it."""
        self.rg2.move(CAP_PICK_OPEN_WIDTH_MM, DOT_STORE_RELEASE_FORCE_N)
        self._wait(0.5)
        _, state = self.check_grip(0.0)
        print(f'Opening check: {state.describe()}', flush=True)
        if state.busy or abs(state.width_mm - CAP_PICK_OPEN_WIDTH_MM) > DOT_STORE_RELEASE_TOLERANCE_MM:
            raise RuntimeError(f'The gripper did not open to {CAP_PICK_OPEN_WIDTH_MM:g} mm ({state.describe()}).')

    def require_cap_pick_at(self, key: str) -> dict:
        stored = getattr(self, 'cap_pick_poses', None)
        if stored is None:
            raise RuntimeError('No holder measurement; run cap_pick_approach first.')
        self.require_flange_at(stored[key], f'pose {key!r}')
        return stored

    def cap_pick_grip(self) -> None:
        """cap_pick part 2: move to the grip pose, push in to the cover under compliance, close, verify the grip.

        Without contact the robot backs out, measures the holder again and retries (CAP_PICK_TOUCH_RETRIES times).
        """
        # 손끝으로만 잡으면 캡이 손가락 안에서 젖혀진다 (2026-12-03 cap_close). cap_store_insert 처럼 커버에
        # 가볍게 닿을 때까지 밀어 손가락을 손잡이 깊이 넣은 뒤 닫는다. 힘 감지는 같은 방식, 값은 CAP_PICK_PUSH_FORCE_N.
        # 접촉이 없을 때만 재시도한다. 충돌·정지·잡기 실패는 그대로 멈춘다.
        for retry in range(CAP_PICK_TOUCH_RETRIES + 1):
            if retry:
                print(f'Did not touch the cover; retry {retry}/{CAP_PICK_TOUCH_RETRIES}.', flush=True)
                self._cap_pick_back_out()
                self._cap_pick_measure_and_go_pre()
            if self._cap_pick_push_and_grip():
                return
        raise RuntimeError(f'Did not touch the cover within {DOT_STORE_SEAT_MAX_MM:g} mm past the grip pose '
                           f'({CAP_PICK_TOUCH_RETRIES + 1} attempts); gripper still open. Check it by eye.')

    def _cap_pick_back_out(self) -> None:
        """Open gripper still around the handle: go back the way in, grip -> 'pre' -> taught view."""
        stored = self.cap_pick_poses
        for key, velocity in (('pre', DOT_STORE_INSERT_VELOCITY), ('view', DOT_STORE_APPROACH_VELOCITY)):
            self.move_flange_watching_force(stored[key], GRIPPER_TCP_Z_MM, velocity * CAP_PICK_SPEED_SCALE, key)

    def _cap_pick_push_and_grip(self) -> bool:
        """One try from 'pre'. False if the cover was not touched; raises if the grip failed."""
        from robo_shot_bridge import cap_vision as cv

        stored = self.require_cap_pick_at('pre')
        self.move_flange_watching_force(stored['grip'], GRIPPER_TCP_Z_MM,
                                        DOT_STORE_INSERT_VELOCITY * CAP_PICK_SPEED_SCALE, 'grip')
        gripped, state = False, None
        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            contacted = self.push_until_opposing_force(
                DOT_STORE_SEAT_MAX_MM, CAP_STORE_PUSH_VELOCITY, CAP_STORE_PUSH_ACCELERATION, CAP_PICK_PUSH_FORCE_N,
            )
            if contacted:
                self.rg2.move(0.0, CAP_PICK_GRIP_FORCE_N)
                self._wait(0.5)
                gripped, state = self.check_grip()
                print(f'Grip check: {state.describe()}', flush=True)
        except BaseException:
            self.stop_motion()
            raise
        finally:
            self.release_compliance()
        seated = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
        extra = seated[:3, 3] - stored['grip'][:3, 3]
        print(f'Pushed {np.linalg.norm(extra):.1f} mm past the grip pose.', flush=True)
        # 들어올리기(carry)는 지금 자세를 잡은 자세로 보고, lift 도 같은 만큼 옮긴다
        stored['lift'] = stored['lift'].copy()
        stored['lift'][:3, 3] += extra
        stored['grip'] = seated
        if not contacted:
            return False
        if not gripped:
            self.set_partial_opening()
            raise RuntimeError(f'Cap handle not gripped ({state.describe()}); opened again, not lifting.')
        self.select_cap_tcp()
        return True

    def cap_pick_carry(self) -> None:
        """cap_pick part 3: lift off the holder, back to the taught view pose, then COVER_START (cap gripped)."""
        stored = getattr(self, 'cap_pick_poses', None)
        if stored is None:
            raise RuntimeError('No holder measurement; run cap_pick_approach first.')
        self.require_cap_gripped('before lifting the cap')
        self.ensure_cap_tcp()
        # 잡을 때 순응 제어로 조금 움직일 수 있어 자세 확인 허용값 대신 가까이 있는지만 본다
        distance, _ = self.flange_error(stored['grip'])
        if distance > CAP_PICK_GRIP_DRIFT_MM:
            raise RuntimeError(f'The robot is {distance:.0f} mm from the grip pose; not lifting.')
        # lift → 보기 자세는 들어올 때 길(보기 → pre)을 거꾸로 가는 직선 이동 (회전 약 10°)
        for key, velocity in (('lift', DOT_STORE_INSERT_VELOCITY), ('view', DOT_STORE_APPROACH_VELOCITY)):
            self.move_flange_watching_force(
                stored[key], CAP_TCP_OFFSET[2], velocity * CAP_PICK_SPEED_SCALE, key, reference=self._base_reference)
            self.require_cap_gripped(f'after moving to {key!r}')
        self.cap_pick_poses = None
        self.clear_markers()
        # 보기 자세 → COVER_START 는 cap_store_leave 와 같은 길: 베이스 +z 로 올라간 뒤 관절 이동
        current = self.get_current_cartesian_position()
        lifted = [current[0], current[1], current[2] + CAP_STORE_LIFT_MM, *current[3:6]]
        print(f'Lifting +z {CAP_STORE_LIFT_MM:g} mm: {format_pose(lifted)}', flush=True)
        self.move_to_pose_by_joints(lifted, self.get_current_joint_positions(), CAP_PICK_SPEED_SCALE)
        self.return_to_cover_start(CAP_PICK_SPEED_SCALE)
        self.require_cap_gripped('at COVER_START')

    def cap_close(self) -> None:
        """Put the held cap back on the open fuel inlet and screw it closed."""
        # 시작 조건: 캡을 쥐고 있고(cap_pick 끝, COVER_START), 손목 카메라에 열린 입구(fuel_inlet)가 보인다.
        # 2026-12-03 현장 확인: push(순응 제어로 들어가 4N + 4mm) → turn(누르며 +90°) 로 닫혔다.
        self.cap_close_approach()
        self.cap_close_push()
        self.cap_close_turn()

    def cap_close_approach(self) -> None:
        """cap_close part 1: find the inlet, line the cap axis up with it, stop CAP_CLOSE_APPROACH_MM in front."""
        from robo_shot_bridge import cap_vision as cv

        if self.cap_vision is None:
            raise NotImplementedError('Inlet vision is not connected (cap_vision is None).')
        self.cap_close_target = None
        self.clear_markers()
        self.require_cap_gripped('before cap_close')
        self.select_cap_close_tcp()  # TCP = 쥔 캡의 축 위 끝 (겨냥·회전 중심)
        point, normal = self.locate_inlet()
        trim = np.array(CAP_CLOSE_TRIM_MM, dtype=float)
        point = point + trim
        current = self.get_current_cartesian_position()
        tilt = math.degrees(math.acos(max(-1.0, min(1.0, float(-normal @ self.tool_z_axis(current))))))
        print(f'Tool z is {tilt:.1f} deg from the inlet axis.', flush=True)
        if tilt > CAP_CLOSE_MAX_TILT_DEG:
            raise RuntimeError(f'The inlet axis is {tilt:.0f} deg from the tool z (limit {CAP_CLOSE_MAX_TILT_DEG:g}); '
                               'not tilting that far.')
        orientation = self.tilt_only_orientation(current, -normal)  # 손잡이 방향(rz)은 그대로
        mid = [float(v) for v in point + normal * CAP_CLOSE_MID_MM] + orientation
        print(f'Moving {CAP_CLOSE_MID_MM:g} mm in front of the inlet: {format_pose(mid)}', flush=True)
        self.move_to_pose_by_joints(mid, self.get_current_joint_positions())
        again = self.locate_inlet(required=False)
        if again is not None:
            change = float(np.linalg.norm(again[0] + trim - point))
            if change <= NOZZLE_MAX_REFINE_MM:
                point = again[0] + trim
                print(f'Inlet corrected by {change:.1f} mm.', flush=True)
            else:
                print(f'Inlet seen {change:.0f} mm away from the first look; keeping the first.', flush=True)
        goal = point + normal * CAP_CLOSE_APPROACH_MM
        now = self.get_current_cartesian_position()
        step = cv.zyz_pose_to_matrix(now)[:3, :3].T @ (goal - np.array(now[:3]))
        self.mark_target(point, 'inlet')  # 보정을 더한 목표
        print(f'Aim = inlet center + trim {np.round(trim, 1)} mm (base).', flush=True)
        print(f'Approaching to {CAP_CLOSE_APPROACH_MM:g} mm in front: tool {np.round(step, 1)} mm', flush=True)
        if math.hypot(step[0], step[1]) >= 0.5:  # 옆 보정만 먼저 (짧은 이동)
            if self.move_tool_watching_force([float(step[0]), float(step[1]), 0.0, 0.0, 0.0, 0.0],
                                             CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION, CAP_OPEN_CONTACT_FORCE_N):
                raise RuntimeError('Unexpected contact while lining up with the inlet.')
        # 툴 +z 로 다가가기: 이동 중에는 Fz 가 늘 4~5N 치우친다 (2026-12-03 실측, 닿지 않았는데 5N 에서 멈춤).
        # 그래서 정지 기준이 아니라 움직이는 중의 힘을 기준으로, 미는 반대쪽 힘만 본다 (닿으면 오류).
        if float(step[2]) > 0.5 and self.push_until_opposing_force(
                float(step[2]), CAP_SERVO_VELOCITY, CAP_SERVO_ACCELERATION, CAP_OPEN_CONTACT_FORCE_N):
            raise RuntimeError('Unexpected contact while approaching the inlet.')
        error = float(np.linalg.norm(goal - np.array(self.get_current_cartesian_position()[:3])))
        if error > CAP_CLOSE_REACH_TOLERANCE_MM:
            raise RuntimeError(f'The approach pose was not reached (off by {error:.0f} mm).')
        if CAP_CLOSE_FINAL_DROP_MM > 0.0:
            down = self.base_z_in_tool(-CAP_CLOSE_FINAL_DROP_MM)
            print(f'Lowering {CAP_CLOSE_FINAL_DROP_MM:g} mm (base -z) in front of the inlet.', flush=True)
            if self.move_tool_watching_force([float(v) for v in down] + [0.0, 0.0, 0.0], CAP_STORE_RAISE_VELOCITY,
                                             CAP_STORE_RAISE_ACCELERATION, CAP_OPEN_CONTACT_FORCE_N):
                raise RuntimeError('Unexpected contact while lowering in front of the inlet.')
            point = point - np.array([0.0, 0.0, CAP_CLOSE_FINAL_DROP_MM])  # 이후(screw)의 기준도 같이 내린다
            self.mark_target(point, 'inlet')
        self.cap_close_target = {'point': point, 'normal': normal}

    def cap_close_push(self) -> None:
        """From wherever the robot is now, push along the tool z under compliance until CAP_CONTACT_FORCE_N."""
        # 손으로 맞춘 자리에서 시험용: 순응 제어로 툴 +z 로 들어가다 미는 반대쪽 힘이 3N 늘면 멈춘다 (돌리거나 놓지 않는다).
        self.require_cap_gripped('before pushing the cap in')
        if self.get_current_tcp_name() == PUMP_TCP:
            raise RuntimeError(f'Active TCP is {PUMP_TCP!r}; not pushing.')
        start = np.array(self.get_current_cartesian_position()[:3])
        print(f'Pushing in under compliance: up to +z {CAP_CLOSE_PUSH_MAX_MM:g} mm until '
              f'{CAP_CONTACT_FORCE_N:g} N against the push.', flush=True)
        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            contacted = self.push_until_opposing_force(
                CAP_CLOSE_PUSH_MAX_MM, CAP_CONTACT_SEARCH_VELOCITY, CAP_CONTACT_SEARCH_ACCELERATION,
                CAP_CONTACT_FORCE_N,
            )
            if contacted and CAP_CLOSE_EXTRA_PUSH_MM > 0.0:
                # 순응 제어 상태라 단단히 막혀 있으면 실제로 들어가지 않고 그만큼 미는 힘이 된다 (1mm 당 약 1.5N)
                print(f'Contact; pushing {CAP_CLOSE_EXTRA_PUSH_MM:g} mm more along the tool z under compliance.',
                      flush=True)
                self.start_tool_relative_position([0.0, 0.0, CAP_CLOSE_EXTRA_PUSH_MM, 0.0, 0.0, 0.0],
                                                  CAP_CONTACT_SEARCH_VELOCITY, CAP_CONTACT_SEARCH_ACCELERATION)
                self.wait_for_motion()
        except BaseException:
            self.stop_motion()
            raise
        finally:
            self.release_compliance()
        now = self.get_current_cartesian_position()
        travelled = float((np.array(now[:3]) - start) @ self.tool_z_axis(now))
        print(f'Moved {travelled:.1f} mm along the tool z.', flush=True)
        if not contacted:
            raise RuntimeError(f'No {CAP_CONTACT_FORCE_N:g} N within {CAP_CLOSE_PUSH_MAX_MM:g} mm; still gripping.')
        print('Contact: stopped (still gripping).', flush=True)

    def cap_close_screw(self) -> None:
        """cap_close part 2: push in until contact, turn under compliance, release and back off."""
        target = getattr(self, 'cap_close_target', None)
        if target is None:
            raise RuntimeError('No inlet measurement; run cap_close_approach first.')
        self.require_cap_gripped('before screwing the cap in')
        self.select_cap_close_tcp()
        goal = target['point'] + target['normal'] * CAP_CLOSE_APPROACH_MM
        error = float(np.linalg.norm(goal - np.array(self.get_current_cartesian_position()[:3])))
        if error > CAP_CLOSE_REACH_TOLERANCE_MM:
            raise RuntimeError(f'The robot is {error:.0f} mm from the approach pose; run cap_close_approach again.')
        print(f'Seating the cap: up to +z {CAP_CLOSE_APPROACH_MM + CAP_CLOSE_PAST_MM:g} mm until '
              f'{CAP_CONTACT_FORCE_N:g} N against the push.', flush=True)
        start = np.array(self.get_current_cartesian_position()[:3])
        # 출발 흔들림 동안은 판정하지 않고, 움직이는 중의 힘을 기준으로 미는 반대쪽 힘만 본다 (힘 기록도 남는다)
        contacted = self.push_until_opposing_force(
            CAP_CLOSE_APPROACH_MM + CAP_CLOSE_PAST_MM,
            CAP_CONTACT_SEARCH_VELOCITY,
            CAP_CONTACT_SEARCH_ACCELERATION,
            CAP_CONTACT_FORCE_N,
        )
        now = self.get_current_cartesian_position()
        travelled = float((np.array(now[:3]) - start) @ self.tool_z_axis(now))
        print(f'Moved {travelled:.1f} mm toward the inlet (inlet face expected at {CAP_CLOSE_APPROACH_MM:g} mm).',
              flush=True)
        if not contacted:
            raise RuntimeError(f'No contact within {CAP_CLOSE_APPROACH_MM + CAP_CLOSE_PAST_MM:g} mm; still gripping.')
        if travelled < CAP_CLOSE_APPROACH_MM - CAP_CLOSE_EARLY_CONTACT_MM:
            raise RuntimeError(f'Contact after only {travelled:.1f} mm, before the inlet; treating it as false and '
                               'still gripping.')
        self.turn_cap_closed_and_release()
        self.cap_close_target = None

    def cap_close_turn(self) -> None:
        """From the seated pose (after cap_close_push): turn +90 deg under compliance, release, back off."""
        self.require_cap_gripped('before turning the cap')
        if self.get_current_tcp_name() == PUMP_TCP:
            raise RuntimeError(f'Active TCP is {PUMP_TCP!r}; not turning.')
        # 회전 중심 = 지금 TCP. 캡 축 TCP(CapClose_*) 여야 캡이 제자리에서 돈다
        self.select_cap_close_tcp()
        self.turn_cap_closed_and_release()
        self.cap_close_target = None

    def turn_cap_closed_and_release(self) -> None:
        """Turn the seated cap +90 deg (opposite of cap_open) under compliance, release, check, back off."""
        self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
        try:
            self._wait(CAP_COMPLIANCE_SETTLE_TIME)
            print(f'Turning {-CAP_UNSCREW_DEG:+g} deg while pressing in {CAP_CLOSE_TURN_PRESS_MM:g} mm '
                  f'(about {CAP_CLOSE_TURN_PRESS_MM * CAP_COMPLIANCE_STIFFNESS[2] / 1000.0:.1f} N).', flush=True)
            self.start_tool_relative_position(
                [0.0, 0.0, CAP_CLOSE_TURN_PRESS_MM, 0.0, 0.0, -CAP_UNSCREW_DEG],  # cap_open 의 반대 방향 + 약하게 누르기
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
        _, state = self.check_grip(0.0)
        print(f'Cap release check: {state.describe()}', flush=True)
        if state.grip_detected or state.busy:
            raise RuntimeError(f'Cap release not confirmed ({state.describe()}); not backing away.')
        self.set_tcp(GRIPPER_TCP)
        self.move_tool_relative_position(
            [0.0, 0.0, -CAP_RETRACT_DISTANCE, 0.0, 0.0, 0.0],
            CAP_RETRACT_VELOCITY,
            CAP_RETRACT_ACCELERATION,
        )
        self.clear_markers()
        print('Cap closed and released.', flush=True)

    def cover_close(self) -> None:
        """Close the fuel-door cover."""
        # 주유구 커버를 닫습니다. 1) 누르는 곳이 보이는 자세로 간다 (cover_close_view). 나머지는 아직 없다.
        self.cover_close_view()
        self.cover_close_touch()
        self.cover_close_push()

    def cover_close_touch(self) -> None:
        """cover_close part 2: close the gripper, find the push point, put the closed fingertips on it (stop on contact)."""
        # 1) 그리퍼를 폭 0 으로 닫는다 2) 열린 커버의 누르는 곳(door_push_point) 을 3D 로 잰다
        # 3) 지금 기울기 그대로 툴 축을 누르는 곳에 옆으로 맞춘다 4) 툴 +z 로 다가가 미는 반대쪽 힘이 생기면 멈춘다
        from robo_shot_bridge import cap_vision as cv

        if self.cap_vision is None:
            raise NotImplementedError('Cover vision is not connected (cap_vision is None).')
        self.clear_markers()
        self.ensure_gripper_tcp()
        self.force_grip_closed()
        point = self.locate_open_cover_push_point()
        # 목표 십자선은 끝난 뒤에도 남겨 둔다 (멈춘 자리와 목표를 비교할 수 있게). 다음 동작이 시작할 때 지운다
        self.mark_target(point, 'push')
        base_to_tcp = cv.zyz_pose_to_matrix(self.get_current_cartesian_position())
        x_mm, y_mm, z_mm = (np.linalg.inv(base_to_tcp) @ np.append(point, 1.0))[:3]
        # 실제 손끝은 TCP 보다 COVER_TIP_SHORT_MM 짧다 → 손끝에서 누르는 곳까지
        reach = float(z_mm) + COVER_TIP_SHORT_MM
        print(f'Push point in the tool frame: x {x_mm:+.1f} y {y_mm:+.1f} z {z_mm:.0f} mm '
              f'(fingertip {reach:.0f} mm away).', flush=True)
        if reach < COVER_CLOSE_TOUCH_MIN_START_MM:
            raise RuntimeError(f'The fingertip is only {reach:.0f} mm from the push point '
                               f'(need {COVER_CLOSE_TOUCH_MIN_START_MM:g}); not approaching.')
        if math.hypot(x_mm, y_mm) >= 0.5:
            if self.move_tool_watching_force([float(x_mm), float(y_mm), 0.0, 0.0, 0.0, 0.0],
                                             COVER_CLOSE_TOUCH_VELOCITY, COVER_CLOSE_TOUCH_ACCELERATION,
                                             CAP_OPEN_CONTACT_FORCE_N):
                raise RuntimeError('Unexpected contact while lining up with the push point.')
        start = np.array(self.get_current_cartesian_position()[:3])
        contacted = self.push_until_opposing_force(  # 움직이는 중의 힘을 기준으로 미는 반대쪽 힘만 본다
            reach + COVER_CLOSE_TOUCH_PAST_MM, COVER_CLOSE_TOUCH_VELOCITY, COVER_CLOSE_TOUCH_ACCELERATION,
            COVER_CLOSE_TOUCH_FORCE_N)
        now = self.get_current_cartesian_position()
        travelled = float((np.array(now[:3]) - start) @ self.tool_z_axis(now))
        print(f'Moved {travelled:.1f} mm toward the push point (expected about {reach:.0f} mm).', flush=True)
        if not contacted:
            raise RuntimeError(f'No contact within {reach + COVER_CLOSE_TOUCH_PAST_MM:.0f} mm.')
        print('The fingertips touch the push point; stopped.', flush=True)
        self.cover_touch_flange = cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())

    def cover_close_push(self) -> None:
        """cover_close part 3: from the touch pose move tool x COVER_CLOSE_SIDE_MM, then tool z COVER_CLOSE_FORWARD_MM
        (no compliance), press along the tool +z like cover_open (1 mm steps, force check) until COVER_CLOSE_PUSH_FORCE_N,
        then always back off along the tool -z. After a successful press, joint-move to HOME."""
        touched = getattr(self, 'cover_touch_flange', None)
        if touched is None:
            raise RuntimeError('No touch pose; run cover_close_touch first.')
        distance, _ = self.flange_error(touched)
        if distance > DOT_STORE_POSE_TOLERANCE_MM:
            raise RuntimeError(f'The robot is {distance:.0f} mm from the touch pose; run cover_close_touch again.')
        self.ensure_gripper_tcp()
        if COVER_CLOSE_IN_MM > 0.0:
            # 손끝이 누르는 곳에 닿아 있으므로 순응 제어로 들어간다 (막히면 그만큼 미는 힘이 될 뿐 세게 부딪히지 않는다)
            before = np.array(self.get_current_cartesian_position()[:3])
            print(f'Going in +z {COVER_CLOSE_IN_MM:g} mm (tool) under compliance.', flush=True)
            self.start_task_compliance(CAP_COMPLIANCE_STIFFNESS)
            try:
                self._wait(CAP_COMPLIANCE_SETTLE_TIME)
                self.start_tool_relative_position([0.0, 0.0, COVER_CLOSE_IN_MM, 0.0, 0.0, 0.0],
                                                  COVER_PUSH_VELOCITY * 2, COVER_PUSH_ACCELERATION * 2)
                self.wait_for_motion()
            except BaseException:
                self.stop_motion()
                raise
            finally:
                self.release_compliance()
            now = self.get_current_cartesian_position()
            went = float((np.array(now[:3]) - before) @ self.tool_z_axis(now))
            print(f'Went in {went:.1f} of {COVER_CLOSE_IN_MM:g} mm.', flush=True)
            if went < COVER_CLOSE_IN_MM - 10.0:
                raise RuntimeError(f'Only went in {went:.0f} of {COVER_CLOSE_IN_MM:g} mm (blocked); not moving sideways.')
        for label, increments in (('sideways', [COVER_CLOSE_SIDE_MM, 0.0, 0.0]),
                                  ('forward', [0.0, 0.0, COVER_CLOSE_FORWARD_MM])):
            before = self.get_current_cartesian_position()
            print(f'Moving {label}: tool {increments} mm', flush=True)
            self.move_tool_relative_position(increments + [0.0, 0.0, 0.0], COVER_PUSH_VELOCITY * 2,
                                             COVER_PUSH_ACCELERATION * 2)
            moved = math.dist(before[:3], self.get_current_cartesian_position()[:3])
            if abs(moved - math.hypot(*increments)) > DOT_STORE_POSE_TOLERANCE_MM:
                raise RuntimeError(f'The {label} move did not happen as asked (moved {moved:.0f} mm).')
        self.cover_touch_flange = None
        # 밀기는 cover_open(press_cover)과 같은 방식: 위치 제어로 COVER_PRESS_STEP_MM 씩 전진 → 멈춰서 베이스 기준 힘을 읽고
        # 시작 전 힘과의 차이 크기가 COVER_CLOSE_PUSH_FORCE_N 이상이면 멈춘다. 결과와 상관없이 마지막엔 툴 -z 로 뺀다.
        start_pose = list(self.get_current_cartesian_position())
        def back_off():
            nonlocal pressed_pose
            pressed_pose = list(self.get_current_cartesian_position())
            print(f'Backing off -z {COVER_CLOSE_RETRACT_MM:g} mm.', flush=True)
            self.move_tool_relative_position([0.0, 0.0, -COVER_CLOSE_RETRACT_MM, 0.0, 0.0, 0.0],
                                             COVER_VELOCITY, COVER_ACCELERATION)

        pressed_pose = start_pose
        try:
            result, force, pushed = self.press_cover_close(start_pose)
        except Exception:
            # 오류(이동 실패·힘 읽기 실패 등)여도 누른 채 두지 않고 뺀다. Ctrl+C(KeyboardInterrupt)는 빼지 않고 그대로 멈춘다.
            back_off()
            raise
        back_off()
        if result == 'overforce':
            raise RuntimeError(f'Cover close force too high ({force:.1f} N > {COVER_ABORT_N:g}) at +{pushed:.0f} mm; '
                               'backed off.')
        if result == 'limit':
            raise RuntimeError(f'No {COVER_CLOSE_PUSH_FORCE_N:g} N within {COVER_CLOSE_PUSH_MAX_MM:g} mm '
                               f'(last {force:.1f} N, backed off). Check the cover by eye.')
        # 닿지 않는 목표는 컨트롤러가 거부해도 movel 이 성공으로 돌아온다. 실제로 물러난 것을 본 뒤에만 관절 이동한다.
        moved = math.dist(pressed_pose[:3], self.get_current_cartesian_position()[:3])
        if moved < COVER_CLOSE_RETRACT_MM - CAP_STORE_RETREAT_TOLERANCE_MM:
            raise RuntimeError(f'Backing off did not happen (moved {moved:.0f} of {COVER_CLOSE_RETRACT_MM:g} mm); '
                               'not moving home.')
        print(f'Returning home {format_pose(poses.HOME)}', flush=True)
        self.move_joints(list(poses.HOME), CAP_RETURN_JOINT_VELOCITY, CAP_RETURN_JOINT_ACCELERATION)

    def press_cover_close(self, start_pose):
        """Advance along the tool +z from start_pose in COVER_PRESS_STEP_MM steps (position control), reading the
        base-frame force after each step; return (result, force change N, pushed mm).

        result: 'pressed' (reached COVER_CLOSE_PUSH_FORCE_N), 'overforce' (above COVER_ABORT_N) or 'limit'.
        """
        origin = np.array(start_pose[:3], dtype=float)
        tool_z = self.tool_z_axis(start_pose)

        def at(depth):
            return [*(origin + tool_z * depth), *start_pose[3:6]]

        self._wait(COVER_SETTLE_TIME)
        baseline = np.array(self.get_tool_force(self._base_reference)[:3], dtype=float)
        print(f'Cover close press: baseline force {np.round(baseline, 1)} N, {COVER_PRESS_STEP_MM:g} mm steps, '
              f'target {COVER_CLOSE_PUSH_FORCE_N:g} N, up to {COVER_CLOSE_PUSH_MAX_MM:g} mm', flush=True)
        log = ForceLog('press_cover_close', baseline, COVER_CLOSE_PUSH_FORCE_N, [0.0, 0.0, COVER_CLOSE_PUSH_MAX_MM])
        outcome, depth, change = 'error', 0.0, 0.0
        try:
            while depth < COVER_CLOSE_PUSH_MAX_MM:
                depth += COVER_PRESS_STEP_MM
                self.move_task_position(at(depth), COVER_PUSH_VELOCITY, COVER_PUSH_ACCELERATION)
                self._wait(0.2)
                force = np.array(self.get_tool_force(self._base_reference)[:3], dtype=float)
                change = float(np.linalg.norm(force - baseline))
                log.add(force, change)
                print(f'  +{depth:.0f} mm force {change:.1f} N', flush=True)
                if change > COVER_ABORT_N:
                    outcome = 'overforce'
                    return outcome, change, depth
                if change >= COVER_CLOSE_PUSH_FORCE_N:
                    outcome = 'pressed'
                    print(f'{COVER_CLOSE_PUSH_FORCE_N:g} N reached at +{depth:.0f} mm; stopped.', flush=True)
                    return outcome, change, depth
            outcome = 'limit'
            return outcome, change, depth
        finally:
            log.close(outcome)

    def locate_open_cover_push_point(self) -> np.ndarray:
        """The push point (door_push_point) of the OPEN cover in the base frame (mm)."""
        from robo_shot_bridge import cap_vision as cv

        self._wait(COVER_SETTLE_TIME)
        # 열린 커버의 누르는 곳은 비스듬히 보여 잘 안 잡힌다: 평소의 2배 프레임을 보고 한 번만 잡혀도 쓴다
        view = self.cap_vision.measure_cover_3d(COVER_CLOSE_PUSH_FRAMES)
        if view.push is None or view.push_frames < COVER_PUSH_MIN_FOUND:
            raise RuntimeError(f'Push point not found ({view.push_frames}/{view.frames}); '
                               f'open cover seen {view.opened}/{view.frames}.')
        print(f'Push point seen in {view.push_frames}/{view.frames} frames.', flush=True)
        u, v, depth_mm = view.push
        fx, fy, cx, cy = self.cap_vision.intrinsics()
        base_to_camera = (cv.zyz_pose_to_matrix(self.get_current_tool_flange_position())
                          @ self.cap_vision.flange_to_camera_pose())
        point = (base_to_camera @ np.array([(u - cx) * depth_mm / fx, (v - cy) * depth_mm / fy, depth_mm, 1.0]))[:3]
        print(f'Push point pixel ({u:.0f}, {v:.0f}) depth {depth_mm:.0f} mm -> base {np.round(point, 1)}', flush=True)
        if np.linalg.norm(point - np.array(self.get_current_cartesian_position()[:3])) > COVER_MAX_DISTANCE_MM:
            raise RuntimeError(f'Push point is more than {COVER_MAX_DISTANCE_MM:g} mm from the TCP.')
        return point

    def cover_close_view(self) -> None:
        """cover_close part 1: back off along the tool -z, then joint-move to COVER_CLOSE_VIEW_J."""
        self.clear_markers()
        self.ensure_gripper_tcp()
        before = self.get_current_cartesian_position()
        print(f'Backing off -z {COVER_CLOSE_BACKOFF_MM:g} mm (tool).', flush=True)
        self.move_tool_relative_position(
            [0.0, 0.0, -COVER_CLOSE_BACKOFF_MM, 0.0, 0.0, 0.0], COVER_VELOCITY, COVER_ACCELERATION)
        # 닿지 않는 목표는 컨트롤러가 거부해도 movel 이 성공으로 돌아온다. 실제로 물러났는지 본 뒤에만 관절 이동한다.
        moved = math.dist(before[:3], self.get_current_cartesian_position()[:3])
        if moved < COVER_CLOSE_BACKOFF_MM - CAP_STORE_RETREAT_TOLERANCE_MM:
            raise RuntimeError(f'Backing off did not happen (moved {moved:.0f} of {COVER_CLOSE_BACKOFF_MM:g} mm); '
                               'not moving to the cover view.')
        print(f'Moving to the cover view joints {format_pose(poses.COVER_CLOSE_VIEW_J)}', flush=True)
        self.move_joints(list(poses.COVER_CLOSE_VIEW_J), CAP_RETURN_JOINT_VELOCITY, CAP_RETURN_JOINT_ACCELERATION)
        self._wait(COVER_SETTLE_TIME)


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
