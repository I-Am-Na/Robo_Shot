"""손목 카메라 녹화와 분석 도우미 (카메라·ROS 없이)."""

import csv
import threading
import time

import numpy as np
import pytest

from robo_shot_bridge import video_record as vr


class FakeVision:
    def __init__(self):
        self._lock = threading.Lock()
        self._seq, self._frame = 0, None
        self._depth = np.full((48, 64), 300, np.uint16)
        self._intrinsics = (50.0, 50.0, 32.0, 24.0)
        self._status = "testing"
        self._last_preview = None
        self._tf = None  # 자세는 못 읽는다 → 빈 칸

    def flange_to_camera_pose(self):
        return np.eye(4)

    def tick(self):
        with self._lock:
            self._seq += 1
            self._frame = np.full((48, 64, 3), self._seq % 255, np.uint8)
        self._last_preview = self._frame


def test_recorder_writes_video_frames_events_and_depth(tmp_path):
    vision = FakeVision()
    recorder = vr.Recorder(vision, tmp_path / "rec")
    recorder.mark_event("start cap_close_approach")
    for _ in range(8):
        vision.tick()
        time.sleep(0.12)
    recorder.stop()
    rows = vr.load_frames(tmp_path / "rec")
    assert len(rows) >= 5
    assert rows[0]["event"] == "start cap_close_approach" and rows[0]["has_depth"] == "1"
    assert (tmp_path / "rec" / "raw.webm").stat().st_size > 0
    assert (tmp_path / "rec" / "preview.webm").exists()
    assert list((tmp_path / "rec" / "depth").glob("*.npz"))
    assert (tmp_path / "rec" / "camera.json").exists()


def rows_at(times, events=()):
    return [{"elapsed_s": str(t), "event": events[i] if i < len(events) else ""} for i, t in enumerate(times)]


def test_pick_frames_by_interval_time_and_event():
    rows = rows_at([0.0, 0.1, 0.5, 1.0, 1.1, 2.05], events=("", "", "", "start x"))
    assert vr.pick_frames(rows, 1.0, (), False) == [0, 3, 5]
    assert vr.pick_frames(rows, 1.0, (1.05,), False) == [3]
    assert vr.pick_frames(rows, 1.0, (), True) == [2, 3]


def test_base_point_uses_the_recorded_pose_and_camera():
    row = {"x": "100", "y": "0", "z": "0", "qx": "0", "qy": "0", "qz": "0", "qw": "1"}
    camera = {"intrinsics": [50.0, 50.0, 32.0, 24.0], "flange_to_camera": np.eye(4).tolist()}
    assert vr.base_point(row, camera, 32.0, 24.0, 300.0) == pytest.approx([100.0, 0.0, 300.0])
    assert vr.base_point({**row, "x": ""}, camera, 32.0, 24.0, 300.0) is None
