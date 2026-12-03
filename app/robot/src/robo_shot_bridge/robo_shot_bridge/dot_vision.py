"""캡 거치대 위의 색 점 2개(빨강=경첩 쪽, 파랑=바깥쪽)를 손목 카메라로 재는 확인 도구. 로봇은 움직이지 않는다.

  ros2 run robo_shot_bridge holder_dots            # 20번 재서 값과 흔들림을 출력
  ros2 run robo_shot_bridge holder_dots --teach    # 거치대 측정 + 손으로 맞춘 A·B·C 자세를 TEACH_FILE 에 저장 (cap_store)
  ros2 run robo_shot_bridge holder_dots --teach-pick  # 캡 집기 자세를 TEACH_PICK_FILE 에 저장 (cap_pick)

점의 3D 위치는 점 하나의 깊이를 쓰지 않고, 두 점 둘레(흰 커버)의 깊이에 평면을 맞춘 뒤
점 중심의 시선과 만나는 곳으로 구한다 (점 두 개의 깊이 흔들림이 각도 오차가 되지 않게).
배경의 다른 빨강·파랑 물체는 두 점 사이 거리(DOT_DISTANCE_MM)로 걸러낸다.
카메라 원본·깊이·표시 이미지는 OUTPUT_DIR 에 남는다 (검출에 실패해도 원본은 남는다).
"""

import argparse
import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np

from robo_shot_bridge.cap_vision import BASE_FRAME, FLANGE_FRAME, CapVisionError, quaternion_to_rotation

DOT_DISTANCE_MM = 40.0  # 두 점 중심 사이 실측 거리 (2026-12-02)
DOT_DISTANCE_TOLERANCE_MM = 8.0
HSV_RANGES = {  # OpenCV HSV (H 0~180)
    "red": (((0, 70, 50), (10, 255, 255)), ((160, 70, 50), (180, 255, 255))),
    "blue": (((100, 90, 40), (135, 255, 255)),),
}
MIN_AREA_PX = 80
MIN_FILL = 0.65  # 외접원 대비 면적 (비스듬히 보면 타원이 되므로 낮게)
RING_INNER, RING_OUTER = 1.3, 2.2  # 평면을 맞출 깊이 영역: 점 반지름의 배수
DEPTH_RANGE_MM = (50.0, 1000.0)
PLANE_OUTLIER_MM = 3.0
OUTPUT_DIR = Path.home() / ".ros" / "robo_shot_dots"
TEACH_FILE = OUTPUT_DIR / "teach.json"
TEACH_POSES = (("a", "A (거치대에 닿기 직전 접근 자세)"),
               ("b", "B (거치 완료 자세, 아직 쥔 채)"),
               ("c", "C (그리퍼를 열고 캡을 건드리지 않게 빠진 자세)"))
TEACH_PICK_FILE = OUTPUT_DIR / "teach_pick.json"
TEACH_PICK_POSES = (
    ("pre", "집기 직전 (그리퍼 20mm, 여기서 '잡는 자세'까지 곧게 가도 안 걸리는 곳)"),
    ("grip", "잡는 자세 (닫으면 손잡이가 잡히는 곳)"),
    ("lift", "들어올린 자세 (캡을 쥔 채 거치대 테두리를 벗어난 곳)"),
)


def find_dots(frame, color: str) -> list:
    """frame(BGR)에서 color 점 후보 [(u, v, 반지름 px)] 를 큰 것부터."""
    import cv2

    hsv = cv2.cvtColor(cv2.GaussianBlur(frame, (3, 3), 0), cv2.COLOR_BGR2HSV)
    mask = np.zeros(frame.shape[:2], np.uint8)
    for low, high in HSV_RANGES[color]:
        mask |= cv2.inRange(hsv, np.array(low), np.array(high))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    found = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        area = cv2.contourArea(contour)
        if area < MIN_AREA_PX:
            continue
        radius = cv2.minEnclosingCircle(contour)[1]
        if area / (math.pi * radius * radius) < MIN_FILL:
            continue
        m = cv2.moments(contour)
        found.append((m["m10"] / m["m00"], m["m01"] / m["m00"], math.sqrt(area / math.pi)))
    return sorted(found, key=lambda dot: -dot[2])


def ring_points(depth, dots, intrinsics) -> np.ndarray:
    """점들 둘레 고리 영역의 깊이를 카메라 좌표 3D 점(mm)으로."""
    fx, fy, cx, cy = intrinsics
    v, u = np.mgrid[0:depth.shape[0], 0:depth.shape[1]]
    ring = np.zeros(depth.shape, bool)
    inner = np.zeros(depth.shape, bool)
    for du, dv, radius in dots:
        distance = np.hypot(u - du, v - dv)
        ring |= distance <= RING_OUTER * radius
        inner |= distance <= RING_INNER * radius
    z = depth.astype(float)
    use = ring & ~inner & (z > DEPTH_RANGE_MM[0]) & (z < DEPTH_RANGE_MM[1])
    z = z[use]
    return np.column_stack([(u[use] - cx) / fx * z, (v[use] - cy) / fy * z, z])


def fit_plane_robust(points, iterations: int = 4):
    """(중심, 법선). 평면에서 PLANE_OUTLIER_MM 넘게 벗어난 점(거치대 등)은 빼고 다시 맞춘다."""
    if len(points) < 50:
        raise CapVisionError(f"점 둘레의 깊이가 부족합니다 ({len(points)}개).")
    keep = np.abs(points[:, 2] - np.median(points[:, 2])) < 30.0
    for _ in range(iterations):
        if keep.sum() < 50:
            raise CapVisionError("점 둘레에서 평면을 찾지 못했습니다.")
        center = points[keep].mean(axis=0)
        normal = np.linalg.svd(points[keep] - center, full_matrices=False)[2][2]
        keep = np.abs((points - center) @ normal) < PLANE_OUTLIER_MM
    return center, normal


def ray_on_plane(u, v, intrinsics, center, normal) -> np.ndarray:
    """픽셀 (u, v) 의 시선이 평면과 만나는 카메라 좌표 점(mm)."""
    fx, fy, cx, cy = intrinsics
    ray = np.array([(u - cx) / fx, (v - cy) / fy, 1.0])
    return ray * float(center @ normal) / float(ray @ normal)


def measure_dots(frame, depth, intrinsics):
    """(빨강 3D, 파랑 3D, (빨강 점, 파랑 점)). 거리가 DOT_DISTANCE_MM 에 가장 맞는 빨강·파랑 짝을 고른다."""
    if depth is None or depth.shape[:2] != frame.shape[:2]:
        raise CapVisionError("컬러에 정렬된 깊이 영상이 없습니다.")
    reds, blues = find_dots(frame, "red"), find_dots(frame, "blue")
    if not reds or not blues:
        raise CapVisionError(f"점을 찾지 못했습니다 (빨강 후보 {len(reds)}, 파랑 후보 {len(blues)}).")
    best, seen = None, []
    for red in reds[:5]:
        for blue in blues[:5]:
            if not 0.5 < red[2] / blue[2] < 2.0:
                continue
            try:
                center, normal = fit_plane_robust(ring_points(depth, (red, blue), intrinsics))
            except CapVisionError:
                continue
            a = ray_on_plane(red[0], red[1], intrinsics, center, normal)
            b = ray_on_plane(blue[0], blue[1], intrinsics, center, normal)
            distance = float(np.linalg.norm(a - b))
            seen.append(distance)
            error = abs(distance - DOT_DISTANCE_MM)
            if error <= DOT_DISTANCE_TOLERANCE_MM and (best is None or error < best[0]):
                best = (error, a, b, (red, blue))
    if best is None:
        text = ", ".join(f"{d:.0f}" for d in seen) or "계산 불가"
        raise CapVisionError(f"거리가 {DOT_DISTANCE_MM:g}mm 인 빨강·파랑 짝이 없습니다 (후보 거리 mm: {text}).")
    return best[1], best[2], best[3]


def holder_pose(red, blue):
    """베이스 좌표의 두 점 → (중간점 mm, 빨강→파랑의 수평 방향 도)."""
    along = np.asarray(blue, float) - np.asarray(red, float)
    return (np.asarray(red, float) + blue) / 2.0, math.degrees(math.atan2(along[1], along[0]))


def shift_pose(flange, taught, now) -> np.ndarray:
    """티칭한 플랜지 4x4 를 거치대가 움직인 만큼(위치 + 수직축 회전) 옮긴다. taught, now = (중간점, 도)."""
    turn = math.radians(now[1] - taught[1])
    rotation = np.array([[math.cos(turn), -math.sin(turn), 0.0],
                         [math.sin(turn), math.cos(turn), 0.0],
                         [0.0, 0.0, 1.0]])
    moved = np.eye(4)
    moved[:3, :3] = rotation @ flange[:3, :3]
    moved[:3, 3] = rotation @ (flange[:3, 3] - np.asarray(taught[0], float)) + np.asarray(now[0], float)
    return moved


def measure_holder(vision, count: int):
    """새 프레임 count 개로 잰 베이스 좌표 (중간점, 도)의 중앙값. 90% 이상 검출해야 한다."""
    intrinsics = vision.intrinsics()
    frames = vision._fresh_frames_with_depth(count)
    transform = base_to_camera(vision)
    poses, last_error = [], None
    for frame, depth in frames:
        try:
            red, blue, _ = measure_dots(frame, depth, intrinsics)
        except CapVisionError as error:
            last_error = error
            continue
        poses.append(holder_pose((transform @ np.append(red, 1.0))[:3], (transform @ np.append(blue, 1.0))[:3]))
    if len(poses) < 0.9 * count:
        raise CapVisionError(f"검출 {len(poses)}/{count}: {last_error}")
    middle = np.median([m for m, _ in poses], axis=0)
    angles = np.degrees(np.unwrap(np.radians([a for _, a in poses])))
    return middle, float(np.median(angles))


def base_to_flange(vision) -> np.ndarray:
    """TF 의 베이스→플랜지 4x4 (mm). TCP 설정과 상관없다."""
    from rclpy.duration import Duration
    from rclpy.time import Time

    t = vision._tf.lookup_transform(BASE_FRAME, FLANGE_FRAME, Time(), timeout=Duration(seconds=3.0))
    q, p = t.transform.rotation, t.transform.translation
    matrix = np.eye(4)
    matrix[:3, :3] = quaternion_to_rotation(q.x, q.y, q.z, q.w)
    matrix[:3, 3] = np.array([p.x, p.y, p.z]) * 1000.0
    return matrix


def base_to_camera(vision) -> np.ndarray:
    """TF(베이스→플랜지)와 손-눈 보정으로 베이스→카메라 4x4 (mm)."""
    return base_to_flange(vision) @ vision.flange_to_camera_pose()


def teach(vision, count: int, teach_poses=TEACH_POSES, path=None, view_state: str = "캡을 쥔 채") -> None:
    """거치대를 재고, 사람이 로봇을 옮길 때마다 Enter 를 받아 플랜지 자세를 저장한다."""
    path = path or TEACH_FILE
    total = len(teach_poses) + 1
    input(f"\n[1/{total}] {view_state} 보기 자세에서 로봇과 커버를 멈추고 Enter ")
    view = base_to_flange(vision)
    middle, angle = measure_holder(vision, count)
    print(f"  거치대: 중간점 {np.round(middle, 1)} mm, 회전 {angle:.1f} 도")
    record = {"time": datetime.now().isoformat(timespec="seconds"),
              "holder": {"middle": middle.tolist(), "angle_deg": angle}, "view": view.tolist()}
    for number, (key, label) in enumerate(teach_poses, start=2):
        input(f"\n[{number}/{total}] 커버는 건드리지 말고 {label} 로 옮긴 뒤 멈추고 Enter ")
        flange = base_to_flange(vision)
        record[key] = flange.tolist()
        print(f"  플랜지 위치 {np.round(flange[:3, 3], 1)} mm")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    stamped = OUTPUT_DIR / f"{path.stem}_{datetime.now():%Y%m%d_%H%M%S}.json"
    for target in (stamped, path):
        target.write_text(json.dumps(record, indent=1))
    print(f"\n저장: {path} (사본 {stamped.name})")


def report(label: str, values) -> None:
    values = np.asarray(values, float)
    print(f"  {label:<22} 평균 {values.mean():8.1f}   표준편차 {values.std():5.2f}   "
          f"폭 {values.max() - values.min():5.2f}")


def main() -> None:
    import cv2
    import rclpy

    from robo_shot_bridge.cap_vision import CapHandleVision

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=20, help="측정 횟수")
    parser.add_argument("--robot-id", default="dsr01")
    parser.add_argument("--teach", action="store_true", help="거치대와 A·B·C 자세를 기록 (cap_store)")
    parser.add_argument("--teach-pick", action="store_true", help="거치대와 캡 집기 자세를 기록 (cap_pick)")
    args = parser.parse_args()

    rclpy.init()
    vision = CapHandleVision(args.robot_id)  # 모델은 불러오지 않는다
    try:
        if args.teach:
            teach(vision, args.count)
            return
        if args.teach_pick:
            teach(vision, args.count, TEACH_PICK_POSES, TEACH_PICK_FILE, "빈 그리퍼로, 캡이 거치대에 있는 상태에서")
            return
        intrinsics = vision.intrinsics()
        frames = vision._fresh_frames_with_depth(args.count)
        try:
            transform = base_to_camera(vision)
        except Exception as error:  # noqa: BLE001 - tf2 예외 종류가 여러 개
            transform = None
            print(f"로봇 자세(TF)를 읽지 못해 카메라 좌표로만 출력합니다: {error}")

        results, last_dots, last_error = [], None, None
        for frame, depth in frames:
            try:
                red, blue, last_dots = measure_dots(frame, depth, intrinsics)
                results.append((red, blue))
            except CapVisionError as error:
                last_error = error

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        frame, depth = frames[-1]
        cv2.imwrite(str(OUTPUT_DIR / f"{stamp}_raw.png"), frame)
        if depth is not None:
            np.save(OUTPUT_DIR / f"{stamp}_depth.npy", depth)
        marked = frame.copy()
        for name in HSV_RANGES:
            for u, v, radius in find_dots(frame, name):
                cv2.circle(marked, (int(u), int(v)), int(radius), (0, 255, 255), 1)
        for u, v, radius in last_dots or ():
            cv2.circle(marked, (int(u), int(v)), int(radius) + 3, (0, 255, 0), 2)
        cv2.imwrite(str(OUTPUT_DIR / f"{stamp}_marked.png"), marked)
        print(f"저장: {OUTPUT_DIR}/{stamp}_*  (노랑=후보, 초록=선택)")

        print(f"검출 {len(results)}/{len(frames)}")
        if not results:
            raise SystemExit(f"측정 실패: {last_error}")
        reds = np.array([r for r, _ in results])
        blues = np.array([b for _, b in results])
        report("두 점 거리 (mm)", np.linalg.norm(reds - blues, axis=1))
        report("카메라 거리 (mm)", (reds[:, 2] + blues[:, 2]) / 2.0)
        if transform is None:
            return
        poses = [holder_pose((transform @ np.append(r, 1.0))[:3], (transform @ np.append(b, 1.0))[:3])
                 for r, b in results]
        for axis, name in enumerate("xyz"):
            report(f"중간점 베이스 {name} (mm)", [middle[axis] for middle, _ in poses])
        angles = np.degrees(np.unwrap(np.radians([angle for _, angle in poses])))
        report("수평 회전 (도)", angles)
    finally:
        vision.destroy()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
