"""손목 카메라로 주유캡 손잡이 바 방향을 재서, 그리퍼를 TCP 기준 몇 도(rz) 돌려야 하는지 계산한다.

모델 (app/wrist/README.md "캡 손잡이 각도")
  wrist_yolo11s_v12.pt  : 캡 박스 (fuel_cap_attached 등)
  cap_handle_obb_v2.pt : 손잡이 바 회전 박스 (OBB)  → 중심이 캡 박스 안에 있는 바만 쓴다

계산
  1. 로봇이 멈춘 뒤 FRAME_COUNT 프레임에서 바 방향(영상 기준 0~180°)을 재고, MIN_FOUND 번 이상 찾으면 확정
  2. 영상 방향 → 카메라 좌표 방향 벡터 → TCP 좌표 방향 벡터 (TF link_6→camera_color_optical_frame + 현재 TCP/플랜지 자세)
  3. 그리퍼 손가락이 바에 수직으로 닫히도록 TCP z축 회전량 rz 를 구한다 (그리퍼는 180° 대칭 → -90~90°)

미리보기 (preview=True)
  카메라 영상에 두 모델의 검출(부품 박스·손잡이 회전 박스·선택된 손잡이 방향)을 그려
  PREVIEW_TOPIC 으로 발행하고, 화면(DISPLAY)이 있으면 OpenCV 창으로도 띄운다.
  창을 보지 못하는 곳에서는: ros2 run rqt_image_view rqt_image_view /robo_shot/cap_vision/preview

순수 계산 함수(ROS·모델 없음)는 단위 테스트 대상이다. CapHandleVision 만 ROS·ultralytics 를 쓴다.
"""

import math
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

COLOR_TOPIC = "/camera/color/image_raw"
FLANGE_FRAME = "link_6"  # 두산 플랜지 TF 프레임
BASE_FRAME = "base_link"  # 두산 베이스 TF 프레임 (미리보기 십자가를 현재 자세로 다시 투영할 때 쓴다)
MARKER_SIZE_PX = 28
CAMERA_OPTICAL_FRAME = "camera_color_optical_frame"
INFO_TOPIC = "/camera/color/camera_info"
DEPTH_TOPIC = "/camera/aligned_depth_to_color/image_raw"  # 컬러에 정렬된 깊이 (mm, uint16)
DEPTH_MIN_MM, DEPTH_MAX_MM = 50.0, 3000.0
DEPTH_MIN_PIXELS = 20  # 손잡이 영역에서 유효한 깊이 픽셀이 이보다 적으면 깊이 없음
CAP_BOX_DEPTH_FRACTION = 0.5  # 캡 박스 깊이는 박스 가운데 이 비율(가로·세로) 영역에서만 잰다

DETECT_MODEL = "wrist_yolo11s_v13.pt"
HANDLE_MODEL = "cap_handle_obb_v2.pt"
IMGSZ = 960
DETECT_CONF = 0.25  # 캡 박스는 손잡이 오검출을 거르는 데만 쓴다. 실물에서 비스듬히 보면 캡이 0.41 근처라 0.4 는 들쭉날쭉
GATE_FALLBACK_CLASSES = ("fuel_door_open",)  # 캡 박스가 없으면 이 박스 안의 손잡이를 쓴다 (캡은 열린 주유구 문 안에 있다)
HANDLE_CONF = 0.25
FRAME_COUNT = 5  # 멈춘 뒤 볼 프레임 수
MIN_FOUND = 3  # 이 중 손잡이를 찾아야 하는 최소 횟수
MAX_ANGLE_SPREAD_DEG = 10.0  # 프레임 사이 바 방향 차이가 이보다 크면 믿지 않는다
FRAME_TIMEOUT_S = 3.0
TF_TIMEOUT_S = 3.0
# 주유구 커버 열기 (cover_open): 닫힌 커버 박스와 '누르는 곳'(door_push_point)을 본다
COVER_CONF = 0.5  # 커버·누르는 곳 박스는 이 신뢰도 이상만 쓴다 (캡 박스용 DETECT_CONF 보다 엄격)
COVER_CLOSED_CLASS = "fuel_door_closed"
COVER_OPEN_CLASS = "fuel_door_open"
COVER_PUSH_CLASS = "door_push_point"
COVER_PLANE_FRACTION = 0.5  # 커버 평면은 박스 가운데 이 비율(가로·세로) 영역의 깊이 점으로 맞춘다
COVER_PLANE_STEP_PX = 4
COVER_DEPTH_MIN_MM, COVER_DEPTH_MAX_MM = 100.0, 1500.0
COVER_PLANE_MIN_POINTS = 50
COVER_PUSH_WINDOW_PX = 3  # 누르는 곳 깊이는 중심 ±이 픽셀 창의 중앙값
# 주유건 삽입 (pump_fuel): 열린 입구와 노즐 끝
NOZZLE_CONF = 0.4
NOZZLE_PLANE_DEPTH_BAND_MM = 60.0  # 고리의 깊이 중앙값에서 이 이상 벗어난 점은 배경으로 본다
PREVIEW_TOPIC = "/robo_shot/cap_vision/preview"
PREVIEW_WINDOW = "cap_vision"
PREVIEW_PERIOD_S = 0.1  # 미리보기 최대 10fps (검출이 느리면 그만큼 느려진다)
PREVIEW_WINDOW_WIDTH = 960  # 창에 띄울 때 줄이는 폭(px)


class CapVisionError(RuntimeError):
    pass


# --- 순수 계산 ---

def zyz_pose_to_matrix(pose) -> np.ndarray:
    """두산 자세(mm, ZYZ 오일러 도) → 4x4 행렬(mm)."""

    def rot_z(a):
        c, s = math.cos(a), math.sin(a)
        return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])

    def rot_y(a):
        c, s = math.cos(a), math.sin(a)
        return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])

    a, b, c = (math.radians(v) for v in pose[3:6])
    m = np.eye(4)
    m[:3, :3] = rot_z(a) @ rot_y(b) @ rot_z(c)
    m[:3, 3] = pose[:3]
    return m


def matrix_to_zyz_pose(m: np.ndarray) -> list:
    """4x4 행렬(mm) → 두산 자세 [x, y, z, a, b, c] (mm, ZYZ 오일러 도). zyz_pose_to_matrix 의 역."""
    r = m[:3, :3]
    b = math.atan2(math.hypot(r[0, 2], r[1, 2]), r[2, 2])
    if math.sin(b) > 1e-9:
        a = math.atan2(r[1, 2], r[0, 2])
        c = math.atan2(r[2, 1], -r[2, 0])
    else:  # b = 0 또는 180°: a 와 c 가 합쳐져 하나만 정해진다 → c = 0
        a = math.atan2(r[1, 0], r[0, 0]) if r[2, 2] > 0 else math.atan2(-r[1, 0], -r[0, 0])
        c = 0.0
    return [float(v) for v in m[:3, 3]] + [math.degrees(a), math.degrees(b), math.degrees(c)]


def quaternion_to_rotation(x: float, y: float, z: float, w: float) -> np.ndarray:
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])


def bar_from_corners(corners) -> tuple[float, float, float, float]:
    """OBB 네 꼭짓점(px) → (cx, cy, 바 방향 0~180°, 바 폭 px). 방향은 긴 변, 폭은 짧은 변."""
    import cv2

    (cx, cy), (w, h), a = cv2.minAreaRect(np.asarray(corners, dtype=np.float32))
    if w < h:
        w, h, a = h, w, a + 90.0
    return float(cx), float(cy), float(a % 180.0), float(h)


def inside(box, x: float, y: float) -> bool:
    x1, y1, x2, y2 = box
    return x1 <= x <= x2 and y1 <= y <= y2


def pick_handle(bars, cap_boxes):
    """캡 박스 안에 중심이 있는 바 중 가장 신뢰도 높은 것. bars: [(cx, cy, deg, width, conf)]."""
    candidates = [b for b in bars if any(inside(box, b[0], b[1]) for box in cap_boxes)]
    return max(candidates, key=lambda b: b[4]) if candidates else None


def mean_axis_deg(angles_deg) -> tuple[float, float]:
    """180° 주기 방향들의 평균(0~180)과 평균에서 가장 먼 차이(도). 0°/180° 경계를 넘어도 맞게 낸다."""
    doubled = [math.radians(2.0 * a) for a in angles_deg]
    mean = math.degrees(math.atan2(sum(map(math.sin, doubled)), sum(map(math.cos, doubled)))) / 2.0 % 180.0
    spread = max(abs(wrap_axis_deg(a - mean)) for a in angles_deg)
    return mean, spread


def wrap_axis_deg(angle: float) -> float:
    """180° 주기 각도를 (-90, 90] 로."""
    a = (angle + 90.0) % 180.0 - 90.0
    return 90.0 if a == -90.0 else a


def image_axis_to_tcp_deg(bar_deg: float, camera_to_tcp_rotation: np.ndarray) -> float:
    """영상 기준 바 방향(도, x 오른쪽·y 아래) → TCP XY 평면 기준 방향(도).

    카메라 광학 좌표계는 X 오른쪽, Y 아래라 영상 방향 (cos, sin) 이 곧 카메라 좌표 방향 벡터다
    (바가 광축에 거의 수직인 면에 있다고 본다).
    """
    a = math.radians(bar_deg)
    d_tcp = camera_to_tcp_rotation @ np.array([math.cos(a), math.sin(a), 0.0])
    if math.hypot(d_tcp[0], d_tcp[1]) < 1e-6:
        raise CapVisionError("바 방향이 TCP z축과 나란해 회전각을 정할 수 없습니다.")
    return math.degrees(math.atan2(d_tcp[1], d_tcp[0]))


def gripper_rz_deg(bar_tcp_deg: float, finger_axis_deg: float) -> float:
    """손가락이 닫히는 방향이 바에 수직이 되도록 TCP z축으로 돌릴 각도 (-90~90°)."""
    return wrap_axis_deg(bar_tcp_deg + 90.0 - finger_axis_deg)


def pixel_offset_to_tcp_mm(px: float, py: float, intrinsics, depth_mm: float,
                           camera_to_tcp_rotation: np.ndarray, tcp_pixel=None) -> tuple[float, float]:
    """영상 점 (px, py) 이 TCP 축(영상 점 tcp_pixel, 기본은 주점)에서 TCP XY 로 몇 mm 떨어졌는지.

    카메라에서 depth_mm 떨어진 평면(광축에 수직)에 점이 있다고 본다. intrinsics = (fx, fy, cx, cy).
    카메라가 TCP 축에서 벗어난 시차는 tcp_pixel 로 보정한다.
    """
    fx, fy, cx, cy = intrinsics
    tx, ty = (cx, cy) if tcp_pixel is None else tcp_pixel
    d_cam = np.array([(px - tx) / fx * depth_mm, (py - ty) / fy * depth_mm, 0.0])
    d_tcp = camera_to_tcp_rotation @ d_cam
    return float(d_tcp[0]), float(d_tcp[1])


def bar_axis_3d(cx: float, cy: float, deg: float, length_px: float, depth, intrinsics,
                window: int = 3, reach: float = 0.35):
    """손잡이 바 방향을 3D(카메라 좌표 단위 벡터)로. 바 양 끝 쪽 두 점의 깊이를 따로 재서 펼친다.

    캡 면이 카메라에 비스듬하면 영상 속 각도만으로는 실제 방향이 틀어지므로, 두 점을 3D 로 바꿔 잇는다.
    중심에서 길이의 ±reach 만큼 떨어진 점 주변 (2·window+1)² 픽셀 깊이 중앙값을 쓴다. 깊이가 없으면 None.
    """
    fx, fy, ppx, ppy = intrinsics
    a = math.radians(deg)
    points = []
    for sign in (-1.0, 1.0):
        u = cx + sign * reach * length_px * math.cos(a)
        v = cy + sign * reach * length_px * math.sin(a)
        iu, iv = int(round(u)), int(round(v))
        patch = depth[max(iv - window, 0):iv + window + 1, max(iu - window, 0):iu + window + 1].astype(float)
        patch = patch[(patch > DEPTH_MIN_MM) & (patch < DEPTH_MAX_MM)]
        if patch.size < 5:
            return None
        z = float(np.median(patch))
        points.append(np.array([(u - ppx) / fx * z, (v - ppy) / fy * z, z]))
    axis = points[1] - points[0]
    length = float(np.linalg.norm(axis))
    return axis / length if length > 1e-6 else None


def handle_point_in_tcp(px: float, py: float, intrinsics, depth_mm: float, flange_to_camera: np.ndarray,
                        base_to_tcp: np.ndarray, base_to_flange: np.ndarray) -> np.ndarray:
    """영상 점 (px, py) 의 3D 위치를 TCP(그리퍼) 좌표계 (x, y, z) mm 로.

    카메라 좌표 점 = ((px-cx)/fx·d, (py-cy)/fy·d, d), d = 카메라에서 그 점까지 광축 방향 거리.
    카메라와 TCP 의 위치 차이(회전+이동)를 모두 반영하므로, 카메라가 손잡이를 정면으로 봐도
    TCP 축이 얼마나 벗어나 있는지(x, y)와 TCP 에서 손잡이까지의 거리(z)가 나온다.
    flange_to_camera, base_to_tcp, base_to_flange 는 4x4 (mm).
    """
    fx, fy, cx, cy = intrinsics
    p_cam = np.array([(px - cx) / fx * depth_mm, (py - cy) / fy * depth_mm, depth_mm, 1.0])
    flange_to_tcp = np.linalg.inv(base_to_flange) @ base_to_tcp
    tcp_to_camera = np.linalg.inv(flange_to_tcp) @ flange_to_camera
    return (tcp_to_camera @ p_cam)[:3]


def camera_to_tcp_rotation(flange_to_camera: np.ndarray, base_to_tcp: np.ndarray,
                           base_to_flange: np.ndarray) -> np.ndarray:
    """카메라 방향 → TCP 방향 회전 행렬 (3x3)."""
    flange_to_tcp = np.linalg.inv(base_to_flange[:3, :3]) @ base_to_tcp[:3, :3]
    return np.linalg.inv(flange_to_tcp) @ flange_to_camera


def fit_plane(points) -> tuple:
    """카메라 좌표 점들(mm)에 평면을 맞춘다 → (중심, 카메라(원점) 쪽을 향한 법선, 중앙값 잔차 mm)."""
    pts = np.asarray(points, dtype=float)
    center = pts.mean(axis=0)
    normal = np.linalg.svd(pts - center)[2][2]
    if float(normal @ -center) < 0.0:
        normal = -normal  # 카메라(원점) 쪽을 향하게
    residual = float(np.median(np.abs((pts - center) @ normal)))
    return center, normal, residual


def depth_points_in_box(depth, box, intrinsics, fraction=COVER_PLANE_FRACTION, step=COVER_PLANE_STEP_PX,
                        depth_min=COVER_DEPTH_MIN_MM, depth_max=COVER_DEPTH_MAX_MM) -> np.ndarray:
    """박스 가운데 fraction 영역의 유효한 깊이 점을 카메라 좌표(mm) N x 3 으로."""
    fx, fy, cx, cy = intrinsics
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    margin = (1.0 - fraction) / 2.0
    height, width = depth.shape[:2]
    points = []
    for v in range(max(0, int(y1 + margin * h)), min(height, int(y2 - margin * h)), step):
        for u in range(max(0, int(x1 + margin * w)), min(width, int(x2 - margin * w)), step):
            z = float(depth[v, u])
            if depth_min < z < depth_max:
                points.append(((u - cx) * z / fx, (v - cy) * z / fy, z))
    return np.array(points).reshape(-1, 3)


@dataclass
class CoverView:
    """주유구 커버 보기 결과 (여러 프레임 종합)."""

    closed: int = 0  # 닫힌 커버가 보인 프레임 수
    opened: int = 0  # 열린 커버가 보인 프레임 수
    frames: int = 0
    push: tuple | None = None  # 누르는 곳 (x px, y px, 깊이 mm)
    push_frames: int = 0
    normal: np.ndarray | None = None  # 커버 평면 법선 (카메라 좌표, 카메라 쪽)
    plane_residual_mm: float = 0.0
    plane_points: int = 0


@dataclass
class Analysis:
    """프레임 1장의 검출 결과."""

    boxes: list = field(default_factory=list)  # [(x1, y1, x2, y2, 이름, conf)] wrist 모델 전체
    caps: list = field(default_factory=list)  # 캡 박스 [(x1, y1, x2, y2)]
    bars: list = field(default_factory=list)  # 손잡이 [(cx, cy, deg, width, conf, corners)]
    chosen: tuple | None = None  # 캡 안의 손잡이 (bars 원소)


def spout_tip(boxes, min_conf: float = NOZZLE_CONF):
    """검출 박스 [(x1, y1, x2, y2, 이름, 신뢰도)] 에서 노즐 끝 픽셀 (u, v). 없으면 None.

    nozzle_spout 박스의 긴 변 양 끝 중 손잡이(nozzle_grip)에서 먼 쪽. 손잡이가 안 보이면 박스 중심.
    """
    spouts = [b for b in boxes if b[4] == "nozzle_spout" and b[5] >= min_conf]
    if not spouts:
        return None
    x1, y1, x2, y2 = max(spouts, key=lambda b: b[5])[:4]
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    grips = [b for b in boxes if b[4] == "nozzle_grip" and b[5] >= min_conf]
    if not grips:
        return cx, cy
    grip = max(grips, key=lambda b: b[5])
    gx, gy = (grip[0] + grip[2]) / 2.0, (grip[1] + grip[3]) / 2.0
    ends = [(x1, cy), (x2, cy)] if (x2 - x1) >= (y2 - y1) else [(cx, y1), (cx, y2)]
    return max(ends, key=lambda e: (e[0] - gx) ** 2 + (e[1] - gy) ** 2)


def inlet_ring_points(depth, box, intrinsics, step: int = 3) -> np.ndarray:
    """입구 박스 둘레 고리(1.8배 안, 1.15배 밖)의 깊이를 카메라 좌표 점(mm)으로. 면과 다른 깊이(배경)는 뺀다."""
    fx, fy, ppx, ppy = intrinsics
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    u, v = np.meshgrid(np.arange(int(cx - 0.9 * w), int(cx + 0.9 * w), step),
                       np.arange(int(cy - 0.9 * h), int(cy + 0.9 * h), step))
    inside_image = (u >= 0) & (u < depth.shape[1]) & (v >= 0) & (v < depth.shape[0])
    ring = inside_image & ~((np.abs(u - cx) < 0.575 * w) & (np.abs(v - cy) < 0.575 * h))
    u, v = u[ring], v[ring]
    z = depth[v, u].astype(float)
    use = (z > COVER_DEPTH_MIN_MM) & (z < COVER_DEPTH_MAX_MM)
    u, v, z = u[use], v[use], z[use]
    if z.size == 0:
        return np.empty((0, 3))
    use = np.abs(z - np.median(z)) < NOZZLE_PLANE_DEPTH_BAND_MM
    u, v, z = u[use], v[use], z[use]
    return np.column_stack([(u - ppx) / fx * z, (v - ppy) / fy * z, z])


@dataclass
class InletView:
    center: np.ndarray  # 입구 중심 (카메라 좌표 mm)
    normal: np.ndarray  # 입구 면 법선, 카메라 쪽 (카메라 좌표)
    residual_mm: float
    points: int


def inlet_from_depth(depth, box, intrinsics) -> InletView:
    """입구 둘레 면에 평면을 맞추고, 박스 중심 시선과 만나는 점을 입구 중심으로 (구멍 안쪽 깊이에 안 속게)."""
    points = inlet_ring_points(depth, box, intrinsics)
    if len(points) < COVER_PLANE_MIN_POINTS:
        raise CapVisionError(f"입구 둘레 depth 점 부족 ({len(points)})")
    center, normal, residual = fit_plane(points)
    fx, fy, ppx, ppy = intrinsics
    ray = np.array([((box[0] + box[2]) / 2.0 - ppx) / fx, ((box[1] + box[3]) / 2.0 - ppy) / fy, 1.0])
    return InletView(ray * float(center @ normal) / float(ray @ normal), normal, residual, len(points))


def project_point(point_base, base_to_camera: np.ndarray, intrinsics):
    """베이스 좌표 점(mm)을 영상 픽셀 (u, v) 로. 카메라 뒤쪽이면 None."""
    fx, fy, cx, cy = intrinsics
    p = np.linalg.inv(base_to_camera) @ np.append(np.asarray(point_base, dtype=float), 1.0)
    if p[2] <= 1.0:
        return None
    return float(fx * p[0] / p[2] + cx), float(fy * p[1] / p[2] + cy)


BOX_COLORS = {  # BGR. 캡 박스는 초록 (0, 200, 0), 목록에 없는 이름은 회색
    "fuel_door_closed": (255, 140, 0), "fuel_door_open": (255, 220, 80), "fuel_cap_attached": (0, 200, 0),
    "fuel_cap_detached": (0, 200, 140), "cap_holder": (180, 105, 255), "fuel_cap_on_holder": (140, 200, 0),
    "fuel_inlet": (0, 140, 255), "fuel_nozzle": (255, 0, 160), "nozzle_spout": (80, 80, 255),
    "nozzle_holder": (220, 60, 160), "door_push_point": (0, 255, 255), "holder_slot": (200, 160, 120),
    "nozzle_grip": (255, 255, 0),
}


def draw_analysis(frame, analysis: Analysis, lines=(), markers=()) -> np.ndarray:
    """검출 결과를 그린 새 이미지. 박스 테두리는 클래스별 색(캡=초록), 안쪽은 비워 둔다. 노랑=손잡이 후보, 빨강=선택된 손잡이와 방향."""
    import cv2

    img = frame.copy()
    colors = [(0, 200, 0) if (x1, y1, x2, y2) in analysis.caps else BOX_COLORS.get(name, (160, 160, 160))
              for x1, y1, x2, y2, name, _ in analysis.boxes]
    for (x1, y1, x2, y2, name, conf), color in zip(analysis.boxes, colors):
        cv2.rectangle(img, (int(x1), int(y1)), (int(x2), int(y2)), color, 2)
        cv2.putText(img, f"{name} {conf:.2f}", (int(x1), max(int(y1) - 6, 12)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1, cv2.LINE_AA)
    for bar in analysis.bars:
        chosen = bar is analysis.chosen
        color = (0, 0, 255) if chosen else (0, 220, 255)
        cv2.polylines(img, [np.asarray(bar[5], dtype=np.int32)], True, color, 3 if chosen else 1)
    if analysis.chosen is not None:
        cx, cy, deg, width, conf, _ = analysis.chosen
        a, r = math.radians(deg), 80
        p1 = (int(cx - r * math.cos(a)), int(cy - r * math.sin(a)))
        p2 = (int(cx + r * math.cos(a)), int(cy + r * math.sin(a)))
        cv2.line(img, p1, p2, (0, 0, 255), 2, cv2.LINE_AA)
        cv2.circle(img, (int(cx), int(cy)), 5, (0, 0, 255), -1)
        cv2.putText(img, f"handle {deg:.1f}deg w={width:.0f}px conf {conf:.2f}", (int(cx) + 10, int(cy) - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2, cv2.LINE_AA)
    height, width = img.shape[:2]
    for u, v, label, color in markers:  # 목표 십자가. 화면 밖이면 가장자리에 (off) 로 표시
        inside_image = 0 <= u < width and 0 <= v < height
        pu, pv = int(min(max(u, 12), width - 12)), int(min(max(v, 12), height - 12))
        cv2.drawMarker(img, (pu, pv), color, cv2.MARKER_CROSS, MARKER_SIZE_PX, 2, cv2.LINE_AA)
        cv2.putText(img, label if inside_image else f"{label} (off)", (pu + 14, max(pv - 10, 12)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)
    for i, text in enumerate(lines):
        y = 28 + 28 * i
        cv2.putText(img, text, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4, cv2.LINE_AA)
        cv2.putText(img, text, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
    return img


HAND_EYE_FILE = "camera_hand_eye.yaml"  # app/robot/config 의 손-눈 보정 (있으면 TF 대신 쓴다)


def find_hand_eye_file() -> Path | None:
    """이 파일 위쪽 폴더에서 app/robot/config/camera_hand_eye.yaml 을 찾는다."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "app" / "robot" / "config" / HAND_EYE_FILE
        if candidate.is_file():
            return candidate
    return None


def load_hand_eye(path) -> np.ndarray:
    """손-눈 보정 파일 → 플랜지→카메라 4x4 (mm)."""
    import yaml

    data = yaml.safe_load(Path(path).read_text())
    pose = np.eye(4)
    pose[:3, :3] = quaternion_to_rotation(*data["quaternion_xyzw"])
    pose[:3, 3] = data["translation_mm"]
    return pose


def find_model_dir() -> Path | None:
    """이 파일 위쪽 폴더에서 app/wrist/models 를 찾는다 (소스·install 어디서 실행해도)."""
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "app" / "wrist" / "models"
        if (candidate / HANDLE_MODEL).is_file():
            return candidate
    return None


# --- ROS + 모델 ---

class CapHandleVision:
    """손목 카메라 컬러 영상을 받아 두고, 요청이 오면 손잡이를 찾아 바 방향을 돌려준다.

    전용 노드를 백그라운드 executor 로 돌린다 (DSR_ROBOT2 노드와 섞지 않는다).
    모델은 처음 필요할 때 불러온다 (ultralytics 가 없어도 노드는 뜬다).
    preview=True 면 미리보기 스레드가 검출 화면을 발행·표시한다.
    """

    def __init__(self, robot_id: str, model_dir: str = "", cap_classes=("fuel_cap_attached",),
                 preview: bool = False, window: bool | None = None):
        import rclpy
        from cv_bridge import CvBridge
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import qos_profile_sensor_data
        from sensor_msgs.msg import CameraInfo, Image
        from tf2_ros import Buffer, TransformListener

        self.cap_classes = tuple(cap_classes)
        hand_eye = find_hand_eye_file()
        self._hand_eye = load_hand_eye(hand_eye) if hand_eye else None  # 없으면 TF(URDF 공칭값)
        self._model_dir = Path(model_dir) if model_dir else find_model_dir()
        self._models = None
        self._model_error: str | None = None
        self._model_lock = threading.Lock()  # 측정과 미리보기가 모델을 동시에 쓰지 않게
        self._bridge = CvBridge()
        self._lock = threading.Lock()
        self._frame = None
        self._header = None
        self._seq = 0
        self._status = "waiting"  # 미리보기에 함께 보일 최근 측정 결과
        self._markers = []  # 미리보기에 십자가로 그릴 목표들 [(frame, 점 mm, 이름, BGR)]. set_markers 참고

        self.node = rclpy.create_node("robo_shot_cap_vision", namespace=robot_id)
        self.node.create_subscription(Image, COLOR_TOPIC, self._on_color, qos_profile_sensor_data)
        self.node.create_subscription(CameraInfo, INFO_TOPIC, self._on_info, qos_profile_sensor_data)
        self.node.create_subscription(Image, DEPTH_TOPIC, self._on_depth, qos_profile_sensor_data)
        self._depth = None
        self._intrinsics = None
        self._preview_pub = self.node.create_publisher(Image, PREVIEW_TOPIC, 1) if preview else None
        self._tf = Buffer()
        self._tf_listener = TransformListener(self._tf, self.node)
        self._executor = SingleThreadedExecutor()
        self._executor.add_node(self.node)
        self._spin_thread = threading.Thread(target=self._executor.spin, daemon=True)
        self._spin_thread.start()

        self._last_preview = None  # 녹화(video_record)가 쓰는 마지막 미리보기 화면
        self._recorder = None
        self._preview_stop = threading.Event()
        self._preview_thread = None
        if preview:
            show = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) if window is None else window
            self._preview_thread = threading.Thread(target=self._preview_loop, args=(show,), daemon=True)
            self._preview_thread.start()

    def _on_color(self, msg) -> None:
        frame = self._bridge.imgmsg_to_cv2(msg, desired_encoding="bgr8")
        with self._lock:
            self._frame, self._header, self._seq = frame, msg.header, self._seq + 1

    def _on_depth(self, msg) -> None:
        depth = self._bridge.imgmsg_to_cv2(msg)
        with self._lock:
            self._depth = depth

    def _on_info(self, msg) -> None:
        self._intrinsics = (msg.k[0], msg.k[4], msg.k[2], msg.k[5])

    def intrinsics(self):
        """(fx, fy, cx, cy) 픽셀 단위. camera_info 가 아직 없으면 잠깐 기다린다."""
        deadline = time.monotonic() + FRAME_TIMEOUT_S
        while self._intrinsics is None:
            if time.monotonic() > deadline:
                raise CapVisionError(f"카메라 정보가 들어오지 않습니다 ({INFO_TOPIC}).")
            time.sleep(0.01)
        return self._intrinsics

    def set_markers(self, markers) -> None:
        """미리보기에 십자가로 그릴 점들. markers = [(frame, (x, y, z) mm, 이름, (B, G, R))].

        frame 'base' = 베이스에 고정된 점 (목표), 'flange' = 플랜지 좌표의 점 (로봇과 함께 움직이는 손끝 축 등).
        프레임마다 TF 로 읽은 현재 자세로 다시 투영하므로 로봇이 움직이는 동안에도 목표에 붙어 있다.
        """
        with self._lock:
            self._markers = [(f, np.asarray(p, dtype=float), name, tuple(color)) for f, p, name, color in markers]

    def clear_markers(self) -> None:
        self.set_markers([])

    def _project_markers(self):
        """지금 로봇 자세로 십자가들을 영상 픽셀로 → [(u, v, 이름, 색)]. TF·보정이 없으면 빈 목록."""
        with self._lock:
            markers = list(self._markers)
        if not markers or self._intrinsics is None:
            return []
        from rclpy.duration import Duration
        from rclpy.time import Time

        try:
            t = self._tf.lookup_transform(BASE_FRAME, FLANGE_FRAME, Time(), timeout=Duration(seconds=0.05))
            q, v = t.transform.rotation, t.transform.translation
            base_to_flange = np.eye(4)
            base_to_flange[:3, :3] = quaternion_to_rotation(q.x, q.y, q.z, q.w)
            base_to_flange[:3, 3] = np.array([v.x, v.y, v.z]) * 1000.0
            base_to_camera = base_to_flange @ self.flange_to_camera_pose()
        except Exception:  # noqa: BLE001 - tf2 예외 종류가 여러 개. 못 읽으면 십자가만 생략
            return []
        shown = []
        for frame, point, name, color in markers:
            base_point = point if frame == "base" else (base_to_flange @ np.append(point, 1.0))[:3]
            pixel = project_point(base_point, base_to_camera, self._intrinsics)
            if pixel is not None:
                shown.append((pixel[0], pixel[1], name, color))
        return shown

    def set_status(self, text: str) -> None:
        """미리보기 화면 위쪽에 보일 문구 (영문·숫자만 그려진다)."""
        self._status = text

    def _load_models(self):
        if self._models is None:
            if self._model_dir is None:
                raise CapVisionError("app/wrist/models 폴더를 찾지 못했습니다. vision_model_dir 파라미터를 지정하세요.")
            missing = [name for name in (DETECT_MODEL, HANDLE_MODEL) if not (self._model_dir / name).is_file()]
            if missing:  # 없는 파일을 넘기면 ultralytics 가 GitHub 에서 받으려 한다
                self._model_error = f"model file missing: {', '.join(missing)}"
                raise CapVisionError(f"모델 파일이 없습니다: {', '.join(missing)} ({self._model_dir})")
            try:
                from ultralytics import YOLO
            except ImportError as e:
                self._model_error = "ultralytics not installed"
                raise CapVisionError("ultralytics 가 설치되어 있지 않습니다 (pip install ultralytics).") from e
            self._models = (YOLO(str(self._model_dir / DETECT_MODEL)), YOLO(str(self._model_dir / HANDLE_MODEL)))
        return self._models

    def _fresh_frames(self, count: int):
        """지금 이후에 들어온 프레임 count 개 (로봇이 멈춘 뒤 영상만 쓰기 위해)."""
        with self._lock:
            last = self._seq
        frames, deadline = [], time.monotonic() + FRAME_TIMEOUT_S * count
        while len(frames) < count:
            if time.monotonic() > deadline:
                raise CapVisionError(f"카메라 영상이 들어오지 않습니다 ({COLOR_TOPIC}).")
            with self._lock:
                seq, frame = self._seq, self._frame
            if seq > last:
                frames.append(frame)
                last = seq
            else:
                time.sleep(0.01)
        return frames

    def _fresh_frames_with_depth(self, count: int):
        """지금 이후 컬러 프레임 count 개와, 각 프레임을 받았을 때의 최신 깊이 영상."""
        with self._lock:
            last = self._seq
        pairs, deadline = [], time.monotonic() + FRAME_TIMEOUT_S * count
        while len(pairs) < count:
            if time.monotonic() > deadline:
                raise CapVisionError(f"카메라 영상이 들어오지 않습니다 ({COLOR_TOPIC}).")
            with self._lock:
                seq, frame, depth = self._seq, self._frame, self._depth
            if seq > last:
                pairs.append((frame, depth))
                last = seq
            else:
                time.sleep(0.01)
        return pairs

    def analyze(self, frame, detect_conf: float = DETECT_CONF) -> Analysis:
        """프레임 1장에서 부품 박스·손잡이를 모두 찾고, 캡 박스 안의 손잡이를 고른다."""
        detector, handle = self._load_models()
        with self._model_lock:
            rd = detector.predict(frame, imgsz=IMGSZ, conf=detect_conf, verbose=False)[0]
            rh = handle.predict(frame, imgsz=IMGSZ, conf=HANDLE_CONF, verbose=False)[0]
        result = Analysis()
        for (x1, y1, x2, y2), c, conf in zip(rd.boxes.xyxy.tolist(), rd.boxes.cls.int().tolist(),
                                             rd.boxes.conf.tolist()):
            name = detector.names[c]
            result.boxes.append((x1, y1, x2, y2, name, float(conf)))
            if name in self.cap_classes:
                result.caps.append((x1, y1, x2, y2))
        for q, conf in zip(rh.obb.xyxyxyxy.cpu().numpy(), rh.obb.conf.tolist()):
            result.bars.append((*bar_from_corners(q), float(conf), q.tolist()))
        gates = result.caps or [(x1, y1, x2, y2) for x1, y1, x2, y2, name, _ in result.boxes
                                if name in GATE_FALLBACK_CLASSES]
        result.chosen = pick_handle(result.bars, gates) if gates else None
        return result

    def measure_handle(self) -> tuple[float, float, float]:
        """멈춘 상태에서 손잡이 (중심 x px, 중심 y px, 바 방향 0~180°)를 여러 프레임으로 확정."""
        self.set_status("measuring...")
        analyses = list(map(self.analyze, self._fresh_frames(FRAME_COUNT)))
        found = [a.chosen for a in analyses if a.chosen]
        if len(found) < MIN_FOUND:
            caps = sum(bool(a.caps) for a in analyses)
            bars = sum(bool(a.bars) for a in analyses)
            self.set_status(f"FAILED: handle {len(found)}/{FRAME_COUNT} (cap box {caps}, bar {bars})")
            raise CapVisionError(
                f"캡 손잡이를 찾지 못했습니다 ({len(found)}/{FRAME_COUNT} 프레임; "
                f"캡 박스가 보인 프레임 {caps}, 손잡이 바가 보인 프레임 {bars})."
            )
        mean, spread = mean_axis_deg([bar[2] for bar in found])
        if spread > MAX_ANGLE_SPREAD_DEG:
            self.set_status(f"FAILED: angle spread {spread:.1f}deg")
            raise CapVisionError(f"손잡이 방향이 프레임마다 다릅니다 (차이 {spread:.1f}°).")
        cx = sum(bar[0] for bar in found) / len(found)
        cy = sum(bar[1] for bar in found) / len(found)
        self.set_status(f"measured handle {mean:.1f}deg ({len(found)}/{FRAME_COUNT}, spread {spread:.1f})")
        return cx, cy, mean

    def measure_handle_3d(self):
        """멈춘 상태에서 손잡이 (중심 x px, 중심 y px, 바 방향 0~180°, 깊이 mm, 3D 바 방향)를 여러 프레임으로 확정.

        깊이 = 손잡이 회전 박스 안 깊이 픽셀의 중앙값 (손잡이 윗면까지 광축 방향 거리).
        3D 바 방향 = 카메라 좌표 단위 벡터 (bar_axis_3d). 깊이로 못 구하면 None.
        """
        import cv2

        self.set_status("measuring...")
        found = []
        analyses = []
        for frame, depth in self._fresh_frames_with_depth(FRAME_COUNT):
            a = self.analyze(frame)
            analyses.append(a)
            if a.chosen is None or depth is None:
                continue
            mask = np.zeros(depth.shape[:2], np.uint8)
            cv2.fillPoly(mask, [np.asarray(a.chosen[5], dtype=np.int32)], 1)
            values = depth[mask > 0].astype(float)
            values = values[(values > DEPTH_MIN_MM) & (values < DEPTH_MAX_MM)]
            if values.size >= DEPTH_MIN_PIXELS:
                (_, _), (w, h), _ = cv2.minAreaRect(np.asarray(a.chosen[5], dtype=np.float32))
                axis = bar_axis_3d(a.chosen[0], a.chosen[1], a.chosen[2], max(w, h), depth, self.intrinsics())
                found.append((a.chosen, float(np.median(values)), axis))
        if len(found) < MIN_FOUND:
            caps = sum(bool(a.caps) for a in analyses)
            bars = sum(bool(a.bars) for a in analyses)
            self.set_status(f"FAILED: handle+depth {len(found)}/{FRAME_COUNT} (cap box {caps}, bar {bars})")
            raise CapVisionError(
                f"캡 손잡이(깊이 포함)를 찾지 못했습니다 ({len(found)}/{FRAME_COUNT} 프레임; "
                f"캡 박스가 보인 프레임 {caps}, 손잡이 바가 보인 프레임 {bars})."
            )
        mean, spread = mean_axis_deg([bar[2] for bar, _, _ in found])
        if spread > MAX_ANGLE_SPREAD_DEG:
            self.set_status(f"FAILED: angle spread {spread:.1f}deg")
            raise CapVisionError(f"손잡이 방향이 프레임마다 다릅니다 (차이 {spread:.1f}°).")
        cx = float(np.median([bar[0] for bar, _, _ in found]))
        cy = float(np.median([bar[1] for bar, _, _ in found]))
        depth_mm = float(np.median([z for _, z, _ in found]))
        axes = [ax for _, _, ax in found if ax is not None]
        axis = None
        if len(axes) >= MIN_FOUND:
            # 방향(±)을 첫 벡터에 맞춰 평균
            total = sum((ax if np.dot(ax, axes[0]) >= 0 else -ax) for ax in axes)
            axis = total / np.linalg.norm(total)
        self.set_status(f"handle {mean:.1f}deg depth {depth_mm:.0f}mm ({len(found)}/{FRAME_COUNT})")
        return cx, cy, mean, depth_mm, axis

    def measure_cap_box_3d(self):
        """멈춘 상태에서 캡 박스 (중심 x px, 중심 y px, 깊이 mm)를 여러 프레임으로 확정.

        손잡이가 일부 가려져 손잡이 모델이 못 찾아도 캡 박스(fuel_cap_attached)는 보일 때 쓴다.
        깊이 = 캡 박스 가운데 CAP_BOX_DEPTH_FRACTION 영역의 깊이 중앙값 (박스 가장자리의 배경을 빼려고).
        """
        cx, cy, depth_mm, _ = self.measure_box_3d(self.cap_classes, "cap box")
        return cx, cy, depth_mm

    def measure_box_3d(self, names, label: str):
        """멈춘 상태에서 names 클래스 박스 (중심 x px, 중심 y px, 깊이 mm, 박스 (x1, y1, x2, y2))를 여러 프레임으로 확정.

        프레임마다 가장 신뢰도 높은 박스를 쓰고, 깊이 = 박스 가운데 CAP_BOX_DEPTH_FRACTION 영역의 깊이 중앙값.
        값은 프레임들의 중앙값.
        """
        names = tuple(names)
        self.set_status(f"measuring {label}...")
        found = []
        for frame, depth in self._fresh_frames_with_depth(FRAME_COUNT):
            a = self.analyze(frame)
            hits = [b for b in a.boxes if b[4] in names]
            if not hits or depth is None:
                continue
            x1, y1, x2, y2, _, _ = max(hits, key=lambda b: b[5])
            cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            hw = (x2 - x1) * CAP_BOX_DEPTH_FRACTION / 2.0
            hh = (y2 - y1) * CAP_BOX_DEPTH_FRACTION / 2.0
            h, w = depth.shape[:2]
            region = depth[max(0, int(cy - hh)):min(h, int(cy + hh) + 1),
                           max(0, int(cx - hw)):min(w, int(cx + hw) + 1)].astype(float).ravel()
            region = region[(region > DEPTH_MIN_MM) & (region < DEPTH_MAX_MM)]
            if region.size >= DEPTH_MIN_PIXELS:
                found.append((cx, cy, float(np.median(region)), (x1, y1, x2, y2)))
        if len(found) < MIN_FOUND:
            self.set_status(f"FAILED: {label} {len(found)}/{FRAME_COUNT}")
            raise CapVisionError(f"{label}(깊이 포함)를 찾지 못했습니다 ({len(found)}/{FRAME_COUNT} 프레임).")
        cx = float(np.median([f[0] for f in found]))
        cy = float(np.median([f[1] for f in found]))
        depth_mm = float(np.median([f[2] for f in found]))
        box = tuple(float(np.median([f[3][i] for f in found])) for i in range(4))
        self.set_status(f"{label} depth {depth_mm:.0f}mm ({len(found)}/{FRAME_COUNT})")
        return cx, cy, depth_mm, box

    def count_class(self, name: str, min_conf: float) -> tuple:
        """멈춘 상태에서 name 클래스가 min_conf 이상으로 보인 프레임 수 → (본 프레임 수, 전체 프레임 수, 최고 신뢰도)."""
        self.set_status(f"checking {name}...")
        found, best = 0, 0.0
        for frame in self._fresh_frames(FRAME_COUNT):
            hits = [b[5] for b in self.analyze(frame).boxes if b[4] == name and b[5] >= min_conf]
            found += bool(hits)
            best = max([best, *hits])
        self.set_status(f"{name} {found}/{FRAME_COUNT} (best conf {best:.2f})")
        return found, FRAME_COUNT, best

    def measure_inlet_3d(self) -> InletView:
        """멈춘 상태에서 열린 주유구 입구(fuel_inlet)를 여러 프레임으로 재 중심·법선(카메라 좌표)을 돌려준다."""
        self.set_status("measuring inlet...")
        boxes, depth_used = [], None
        for frame, depth in self._fresh_frames_with_depth(FRAME_COUNT):
            hits = [b for b in self.analyze(frame).boxes if b[4] == "fuel_inlet" and b[5] >= NOZZLE_CONF]
            if hits and depth is not None:
                boxes.append(max(hits, key=lambda b: b[5])[:4])
                depth_used = depth
        if len(boxes) < MIN_FOUND:
            raise CapVisionError(f"열린 입구(fuel_inlet)를 찾지 못했습니다 ({len(boxes)}/{FRAME_COUNT} 프레임).")
        return inlet_from_depth(depth_used, np.median(np.array(boxes), axis=0), self.intrinsics())

    def measure_spout_tip(self):
        """노즐 끝 픽셀 (u, v) 의 중앙값. 3번 중 2번 이상 못 찾으면 None."""
        tips = [spout_tip(self.analyze(frame).boxes) for frame in self._fresh_frames(3)]
        tips = [t for t in tips if t is not None]
        return tuple(np.median(np.array(tips), axis=0)) if len(tips) >= 2 else None

    def measure_cover_3d(self, count: int = FRAME_COUNT) -> CoverView:
        """멈춘 상태에서 닫힌/열린 커버, 누르는 곳(위치+깊이), 커버 평면 법선을 여러 프레임(count)으로 확정한다."""
        self.set_status("measuring cover...")
        view = CoverView(frames=count)
        pushes, last_closed = [], None
        for frame, depth in self._fresh_frames_with_depth(count):
            boxes = [b for b in self.analyze(frame).boxes if b[5] >= COVER_CONF]
            closed = [b for b in boxes if b[4] == COVER_CLOSED_CLASS]
            view.closed += bool(closed)
            view.opened += any(b[4] == COVER_OPEN_CLASS for b in boxes)
            if closed and depth is not None:
                last_closed = (max(closed, key=lambda b: b[5])[:4], depth)
            push = [b for b in boxes if b[4] == COVER_PUSH_CLASS]
            if push and depth is not None:
                x1, y1, x2, y2 = max(push, key=lambda b: b[5])[:4]
                u, v = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                r = COVER_PUSH_WINDOW_PX
                h, w = depth.shape[:2]
                region = depth[max(0, int(round(v)) - r):min(h, int(round(v)) + r + 1),
                               max(0, int(round(u)) - r):min(w, int(round(u)) + r + 1)].astype(float).ravel()
                region = region[(region > COVER_DEPTH_MIN_MM) & (region < COVER_DEPTH_MAX_MM)]
                if region.size:
                    pushes.append((u, v, float(np.median(region))))
        view.push_frames = len(pushes)
        if pushes:
            view.push = tuple(float(np.median([p[i] for p in pushes])) for i in range(3))
        if last_closed is not None:
            points = depth_points_in_box(last_closed[1], last_closed[0], self.intrinsics())
            view.plane_points = len(points)
            if len(points) >= COVER_PLANE_MIN_POINTS:
                _, view.normal, view.plane_residual_mm = fit_plane(points)
        self.set_status(f"cover closed {view.closed} open {view.opened} push {view.push_frames}/{count}")
        return view

    def measure_bar_deg(self) -> float:
        """멈춘 상태에서 바 방향(영상 기준 0~180°)을 여러 프레임으로 확정."""
        return self.measure_handle()[2]

    def _preview_loop(self, show_window: bool) -> None:
        """최신 프레임마다 검출 화면을 그려 발행하고 (화면이 있으면) 창으로 띄운다."""
        import cv2

        last_seq = 0
        while not self._preview_stop.is_set():
            started = time.monotonic()
            with self._lock:
                seq, frame, header = self._seq, self._frame, self._header
            if frame is None or seq == last_seq:
                time.sleep(0.02)
                continue
            last_seq = seq
            lines = [self._status]
            try:
                img = draw_analysis(frame, self.analyze(frame), lines, self._project_markers())
            except CapVisionError as e:
                img = draw_analysis(frame, Analysis(), lines + [f"no detection: {self._model_error or e}"],
                                    self._project_markers())
            except Exception as e:  # noqa: BLE001 - 미리보기 오류로 측정이 멈추지 않게
                img = draw_analysis(frame, Analysis(), lines + [f"preview error: {type(e).__name__}"])
            self._last_preview = img
            if self._preview_pub is not None:
                msg = self._bridge.cv2_to_imgmsg(img, encoding="bgr8")
                msg.header = header
                self._preview_pub.publish(msg)
            if show_window:
                try:
                    h, w = img.shape[:2]
                    if w > PREVIEW_WINDOW_WIDTH:
                        img = cv2.resize(img, (PREVIEW_WINDOW_WIDTH, int(h * PREVIEW_WINDOW_WIDTH / w)))
                    cv2.imshow(PREVIEW_WINDOW, img)
                    cv2.waitKey(1)
                except cv2.error as e:
                    self.node.get_logger().warn(f"미리보기 창을 띄우지 못해 토픽으로만 발행합니다: {e}")
                    show_window = False
            time.sleep(max(0.0, PREVIEW_PERIOD_S - (time.monotonic() - started)))
        if show_window:
            try:
                cv2.destroyWindow(PREVIEW_WINDOW)
                cv2.waitKey(1)
            except cv2.error:
                pass

    def flange_to_camera(self) -> np.ndarray:
        """TF link_6 → camera_color_optical_frame 회전 (3x3)."""
        return self.flange_to_camera_pose()[:3, :3]

    def flange_to_camera_pose(self) -> np.ndarray:
        """플랜지 → camera_color_optical_frame 4x4 (이동은 mm). 손-눈 보정 파일이 있으면 그 값, 없으면 TF."""
        if self._hand_eye is not None:
            return self._hand_eye.copy()
        from rclpy.duration import Duration
        from rclpy.time import Time

        try:
            t = self._tf.lookup_transform(FLANGE_FRAME, CAMERA_OPTICAL_FRAME, Time(),
                                          timeout=Duration(seconds=TF_TIMEOUT_S))
        except Exception as e:  # noqa: BLE001 - tf2 예외 종류가 여러 개
            raise CapVisionError(f"TF {FLANGE_FRAME} → {CAMERA_OPTICAL_FRAME} 를 찾지 못했습니다: {e}") from e
        q, v = t.transform.rotation, t.transform.translation
        pose = np.eye(4)
        pose[:3, :3] = quaternion_to_rotation(q.x, q.y, q.z, q.w)
        pose[:3, 3] = np.array([v.x, v.y, v.z]) * 1000.0  # TF 는 m
        return pose

    def start_recording(self, directory=None):
        """손목 카메라 녹화를 시작한다 (video_record.Recorder). 녹화 폴더를 돌려준다."""
        from robo_shot_bridge.video_record import Recorder

        if self._recorder is None:
            self._recorder = Recorder(self, directory)
            print(f"Recording the wrist camera to {self._recorder.directory}", flush=True)
        return self._recorder.directory

    def stop_recording(self) -> None:
        if self._recorder is not None:
            self._recorder.stop()
            self._recorder = None

    def mark_event(self, text: str) -> None:
        """녹화 중이면 frames.csv 의 event 칸에 남긴다 (동작 시작·끝 등)."""
        if self._recorder is not None:
            self._recorder.mark_event(text)

    def destroy(self) -> None:
        self.stop_recording()
        self._preview_stop.set()
        if self._preview_thread is not None:
            self._preview_thread.join(timeout=5.0)
        # spin 스레드가 끝난 뒤에 노드를 지워야 종료 때 죽지 않는다
        self._executor.shutdown(timeout_sec=1.0)
        self._spin_thread.join(timeout=2.0)
        self._tf_listener.unregister()
        self.node.destroy_node()
