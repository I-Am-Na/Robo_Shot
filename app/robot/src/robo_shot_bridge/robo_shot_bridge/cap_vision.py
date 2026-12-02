"""손목 카메라로 주유캡 손잡이 바 방향을 재서, 그리퍼를 TCP 기준 몇 도(rz) 돌려야 하는지 계산한다.

모델 (app/wrist/README.md "캡 손잡이 각도")
  wrist_yolo11s_v8.pt  : 캡 박스 (fuel_cap_attached 등)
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
CAMERA_OPTICAL_FRAME = "camera_color_optical_frame"
INFO_TOPIC = "/camera/color/camera_info"
DEPTH_TOPIC = "/camera/aligned_depth_to_color/image_raw"  # 컬러에 정렬된 깊이 (mm, uint16)
DEPTH_MIN_MM, DEPTH_MAX_MM = 50.0, 3000.0
DEPTH_MIN_PIXELS = 20  # 손잡이 영역에서 유효한 깊이 픽셀이 이보다 적으면 깊이 없음
CAP_BOX_DEPTH_FRACTION = 0.5  # 캡 박스 깊이는 박스 가운데 이 비율(가로·세로) 영역에서만 잰다

DETECT_MODEL = "wrist_yolo11s_v8.pt"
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


@dataclass
class Analysis:
    """프레임 1장의 검출 결과."""

    boxes: list = field(default_factory=list)  # [(x1, y1, x2, y2, 이름, conf)] wrist 모델 전체
    caps: list = field(default_factory=list)  # 캡 박스 [(x1, y1, x2, y2)]
    bars: list = field(default_factory=list)  # 손잡이 [(cx, cy, deg, width, conf, corners)]
    chosen: tuple | None = None  # 캡 안의 손잡이 (bars 원소)


def draw_analysis(frame, analysis: Analysis, lines=()) -> np.ndarray:
    """검출 결과를 그린 새 이미지. 초록=캡, 회색=다른 부품, 노랑=손잡이 후보, 빨강=선택된 손잡이와 방향."""
    import cv2

    img = frame.copy()
    for x1, y1, x2, y2, name, conf in analysis.boxes:
        is_cap = (x1, y1, x2, y2) in analysis.caps
        color = (0, 200, 0) if is_cap else (160, 160, 160)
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

    def set_status(self, text: str) -> None:
        """미리보기 화면 위쪽에 보일 문구 (영문·숫자만 그려진다)."""
        self._status = text

    def _load_models(self):
        if self._models is None:
            if self._model_dir is None:
                raise CapVisionError("app/wrist/models 폴더를 찾지 못했습니다. vision_model_dir 파라미터를 지정하세요.")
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

    def analyze(self, frame) -> Analysis:
        """프레임 1장에서 부품 박스·손잡이를 모두 찾고, 캡 박스 안의 손잡이를 고른다."""
        detector, handle = self._load_models()
        with self._model_lock:
            rd = detector.predict(frame, imgsz=IMGSZ, conf=DETECT_CONF, verbose=False)[0]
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
                img = draw_analysis(frame, self.analyze(frame), lines)
            except CapVisionError as e:
                img = draw_analysis(frame, Analysis(), lines + [f"no detection: {self._model_error or e}"])
            except Exception as e:  # noqa: BLE001 - 미리보기 오류로 측정이 멈추지 않게
                img = draw_analysis(frame, Analysis(), lines + [f"preview error: {type(e).__name__}"])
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

    def destroy(self) -> None:
        self._preview_stop.set()
        if self._preview_thread is not None:
            self._preview_thread.join(timeout=5.0)
        # spin 스레드가 끝난 뒤에 노드를 지워야 종료 때 죽지 않는다
        self._executor.shutdown(timeout_sec=1.0)
        self._spin_thread.join(timeout=2.0)
        self._tf_listener.unregister()
        self.node.destroy_node()
