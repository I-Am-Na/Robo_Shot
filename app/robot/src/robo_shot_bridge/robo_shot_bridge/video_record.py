"""손목 카메라(cap_vision) 녹화와 녹화 분석.

녹화 (robot_control --record, 또는 CapHandleVision.start_recording)
  ~/.ros/robo_shot_video/<시각>/
    raw.webm       카메라 원본 (RECORD_FPS, VP8. 우분투 기본 재생기에서 바로 열린다)
    preview.webm   미리보기 화면 (검출 박스·십자선·상태 글자, 미리보기를 켰을 때만)
    frames.csv     프레임마다 시각, 로봇 플랜지 자세(TF), 상태 글자, 사건(동작 시작·끝)
    depth/NNNNNN.npz   DEPTH_EVERY_S 마다 컬러에 정렬된 깊이 (mm)
    camera.json    카메라 내부 값, 플랜지→카메라 변환

분석
  ros2 run robo_shot_bridge analyze_video <폴더>            # 1초마다
  ros2 run robo_shot_bridge analyze_video <폴더> --events  # 동작 시작·끝 직전 프레임
  ros2 run robo_shot_bridge analyze_video <폴더> --at 12.5,30
  → <폴더>/analysis/ 에 검출을 그린 PNG 와 summary.csv (검출 박스 중심, 깊이가 있으면 베이스 좌표 mm)
"""

import argparse
import csv
import json
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

VIDEO_DIR = Path.home() / ".ros" / "robo_shot_video"
RECORD_FPS = 10.0
DEPTH_EVERY_S = 1.0
FRAME_FIELDS = ("frame", "wall_time", "elapsed_s", "has_depth", "x", "y", "z", "qx", "qy", "qz", "qw",
                "status", "event")


class WebmWriter:
    """BGR 프레임을 ffmpeg 로 WebM(VP8) 에 쓴다. OpenCV 의 VP8 은 한 장에 0.1초 넘게 걸려 녹화를 못 따라간다."""

    def __init__(self, path: Path, width: int, height: int):
        command = ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
                   "-s", f"{width}x{height}", "-r", str(RECORD_FPS), "-i", "-",
                   "-c:v", "libvpx", "-deadline", "realtime", "-cpu-used", "8", "-threads", "4",
                   "-b:v", "6M", "-crf", "10", "-pix_fmt", "yuv420p", str(path)]
        # 새 세션: 터미널의 Ctrl+C 가 ffmpeg 에 먼저 가서 뒤 프레임이 빠지지 않게
        self._process = subprocess.Popen(command, stdin=subprocess.PIPE, start_new_session=True)

    def write(self, frame) -> None:
        self._process.stdin.write(np.ascontiguousarray(frame).tobytes())

    def release(self) -> None:
        try:
            self._process.stdin.close()
            self._process.wait(timeout=10.0)
        except (OSError, subprocess.TimeoutExpired) as error:
            self._process.kill()
            print(f"Recording could not be finalized: {error}", flush=True)


class Recorder:
    """CapHandleVision 의 최신 프레임을 RECORD_FPS 로 받아 파일로 남긴다. 실패해도 로봇 동작은 막지 않는다."""

    def __init__(self, vision, directory: Path | None = None):
        self.vision = vision
        self.directory = directory or VIDEO_DIR / datetime.now().strftime("%Y%m%d_%H%M%S")
        (self.directory / "depth").mkdir(parents=True, exist_ok=True)
        self._stop = threading.Event()
        self._events, self._events_lock = [], threading.Lock()
        self._raw = self._preview = None
        self._csv_file = (self.directory / "frames.csv").open("w", newline="")
        self._csv = csv.writer(self._csv_file)
        self._csv.writerow(FRAME_FIELDS)
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def mark_event(self, text: str) -> None:
        with self._events_lock:
            self._events.append(text)

    def _flange_pose(self):
        try:
            from rclpy.duration import Duration
            from rclpy.time import Time

            from robo_shot_bridge.cap_vision import BASE_FRAME, FLANGE_FRAME

            t = self.vision._tf.lookup_transform(BASE_FRAME, FLANGE_FRAME, Time(), timeout=Duration(seconds=0.05))
            p, q = t.transform.translation, t.transform.rotation
            return [p.x * 1000.0, p.y * 1000.0, p.z * 1000.0, q.x, q.y, q.z, q.w]
        except Exception:  # noqa: BLE001 - 자세를 못 읽어도 영상은 남긴다
            return [""] * 7

    def _write_camera_info(self) -> None:
        info = {}
        try:
            info["intrinsics"] = list(self.vision._intrinsics) if self.vision._intrinsics else None
            info["flange_to_camera"] = self.vision.flange_to_camera_pose().tolist()
        except Exception as error:  # noqa: BLE001
            info["error"] = str(error)
        (self.directory / "camera.json").write_text(json.dumps(info, indent=1))

    def _loop(self) -> None:
        started, index, last_seq, last_depth = time.monotonic(), 0, 0, -DEPTH_EVERY_S
        info_written = False
        while not self._stop.is_set():
            tick = time.monotonic()
            with self.vision._lock:
                seq, frame, depth = self.vision._seq, self.vision._frame, self.vision._depth
            preview = getattr(self.vision, "_last_preview", None)
            if frame is not None and seq != last_seq:
                last_seq = seq
                try:
                    if self._raw is None:
                        h, w = frame.shape[:2]
                        self._raw = WebmWriter(self.directory / "raw.webm", w, h)
                    self._raw.write(frame)
                    if preview is not None:
                        if self._preview is None:
                            ph, pw = preview.shape[:2]
                            self._preview = WebmWriter(self.directory / "preview.webm", pw, ph)
                        self._preview.write(preview)
                    elapsed = tick - started
                    has_depth = depth is not None and elapsed - last_depth >= DEPTH_EVERY_S
                    if has_depth:
                        np.savez_compressed(self.directory / "depth" / f"{index:06d}.npz", depth=depth)
                        last_depth = elapsed
                    if not info_written and self.vision._intrinsics is not None:
                        self._write_camera_info()
                        info_written = True
                    with self._events_lock:
                        events, self._events = self._events, []
                    self._csv.writerow([index, datetime.now().isoformat(timespec="milliseconds"), f"{elapsed:.3f}",
                                        int(has_depth), *self._flange_pose(), self.vision._status,
                                        " | ".join(events)])
                    index += 1
                except Exception as error:  # noqa: BLE001
                    print(f"Recording error (continuing): {error}", flush=True)
            time.sleep(max(0.0, 1.0 / RECORD_FPS - (time.monotonic() - tick)))

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3.0)
        for writer in (self._raw, self._preview):
            if writer is not None:
                writer.release()
        self._csv_file.close()
        print(f"Recording saved: {self.directory}", flush=True)


# --- 분석 ---

def load_frames(directory: Path) -> list[dict]:
    with (directory / "frames.csv").open() as handle:
        return list(csv.DictReader(handle))


def pick_frames(rows, every: float, at, events: bool) -> list[int]:
    """분석할 프레임 번호: --at 시각들, --events 면 사건 직전 프레임, 아니면 every 초마다."""
    times = np.array([float(r["elapsed_s"]) for r in rows])
    if at:
        return sorted({int(np.argmin(np.abs(times - t))) for t in at})
    if events:
        chosen = set()
        for i, row in enumerate(rows):
            if row["event"]:
                chosen.update(j for j in (i - 1, i) if j >= 0)
        return sorted(chosen)
    chosen, next_time = [], 0.0
    for i, t in enumerate(times):
        if t >= next_time:
            chosen.append(i)
            next_time = t + every
    return chosen


def nearest_depth(directory: Path, index: int, rows, max_gap_s: float = 0.6):
    """index 에 가장 가까운 깊이 파일 (시간 차이 max_gap_s 이내)."""
    t = float(rows[index]["elapsed_s"])
    best = None
    for i, row in enumerate(rows):
        if row["has_depth"] == "1" and abs(float(row["elapsed_s"]) - t) <= max_gap_s:
            if best is None or abs(float(row["elapsed_s"]) - t) < abs(float(rows[best]["elapsed_s"]) - t):
                best = i
    if best is None:
        return None
    return np.load(directory / "depth" / f"{best:06d}.npz")["depth"]


def base_point(row, camera, u, v, depth_mm):
    """픽셀 + 깊이 → 베이스 좌표 mm. 자세·보정이 없으면 None."""
    from robo_shot_bridge.cap_vision import quaternion_to_rotation

    if not row["x"] or not camera.get("intrinsics") or not camera.get("flange_to_camera"):
        return None
    fx, fy, cx, cy = camera["intrinsics"]
    base_to_flange = np.eye(4)
    base_to_flange[:3, :3] = quaternion_to_rotation(*(float(row[k]) for k in ("qx", "qy", "qz", "qw")))
    base_to_flange[:3, 3] = [float(row[k]) for k in ("x", "y", "z")]
    p = base_to_flange @ np.array(camera["flange_to_camera"]) @ np.array(
        [(u - cx) / fx * depth_mm, (v - cy) / fy * depth_mm, depth_mm, 1.0])
    return p[:3]


def analyze(directory: Path, every: float = 1.0, at=(), events: bool = False) -> Path:
    import cv2
    from ultralytics import YOLO

    from robo_shot_bridge.cap_vision import DETECT_MODEL, NOZZLE_CONF, find_model_dir

    rows = load_frames(directory)
    camera_file = directory / "camera.json"
    camera = json.loads(camera_file.read_text()) if camera_file.exists() else {}
    model = YOLO(str(find_model_dir() / DETECT_MODEL))
    out = directory / "analysis"
    out.mkdir(exist_ok=True)
    old = directory / "raw.mp4"  # 2026-12-04 이전 녹화. 원본이 있으면 변환본보다 먼저 쓴다
    capture = cv2.VideoCapture(str(old if old.exists() else directory / "raw.webm"))
    summary = [("frame", "elapsed_s", "event", "class", "conf", "u", "v", "depth_mm", "base_x", "base_y", "base_z")]
    for index in pick_frames(rows, every, at, events):
        capture.set(cv2.CAP_PROP_POS_FRAMES, index)
        ok, frame = capture.read()
        if not ok:
            continue
        row = rows[index]
        depth = nearest_depth(directory, index, rows)
        result = model.predict(frame, imgsz=960, conf=NOZZLE_CONF, verbose=False)[0]
        image = result.plot()
        for (x1, y1, x2, y2), c, conf in zip(result.boxes.xyxy.tolist(), result.boxes.cls.int().tolist(),
                                             result.boxes.conf.tolist()):
            u, v = (x1 + x2) / 2.0, (y1 + y2) / 2.0
            d = point = None
            if depth is not None:
                patch = depth[int(y1 + (y2 - y1) / 4):int(y2 - (y2 - y1) / 4),
                              int(x1 + (x2 - x1) / 4):int(x2 - (x2 - x1) / 4)].astype(float)
                patch = patch[(patch > 50) & (patch < 3000)]
                if patch.size:
                    d = float(np.median(patch))
                    point = base_point(row, camera, u, v, d)
            cv2.drawMarker(image, (int(u), int(v)), (0, 255, 255), cv2.MARKER_CROSS, 24, 2)
            summary.append((index, row["elapsed_s"], row["event"], model.names[c], f"{conf:.2f}", f"{u:.0f}",
                            f"{v:.0f}", "" if d is None else f"{d:.0f}",
                            *([""] * 3 if point is None else [f"{p:.1f}" for p in point])))
        text = f"t={float(row['elapsed_s']):.1f}s {row['status']} {row['event']}"
        cv2.putText(image, text[:110], (10, image.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 4)
        cv2.putText(image, text[:110], (10, image.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)
        cv2.imwrite(str(out / f"{index:06d}_t{float(row['elapsed_s']):07.1f}.png"), image)
    with (out / "summary.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows(summary)
    print(f"{len(summary) - 1} detections -> {out}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("directory", nargs="?", help="녹화 폴더 (기본: 가장 최근)")
    parser.add_argument("--every", type=float, default=1.0, help="몇 초마다 분석할지")
    parser.add_argument("--at", default="", help="분석할 시각들(초), 쉼표로 구분")
    parser.add_argument("--events", action="store_true", help="동작 시작·끝 직전 프레임만")
    args = parser.parse_args()
    directory = Path(args.directory) if args.directory else max(VIDEO_DIR.iterdir(), key=lambda p: p.stat().st_mtime)
    at = [float(t) for t in args.at.split(",") if t.strip()]
    analyze(directory, args.every, at, args.events)


if __name__ == "__main__":
    main()
