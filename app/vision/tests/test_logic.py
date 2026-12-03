import json

import pytest

from robo_shot_vision.cm_zones import CmLine, CmZones
from robo_shot_vision.config import load_config
from robo_shot_vision.interfaces import PlateDetection
from robo_shot_vision.pipeline import Pipeline
from robo_shot_vision.plate import normalize_plate
from robo_shot_vision.stabilizer import Observation, Report, Stabilizer


class FakeZones:
    """시험용 구역: 박스 아래 가운데가 1번(x<50) / 2번(60≤x<110) 라인의 정지 구역(y 50~100)이면 정상,
    1번 위쪽(y 0~50)이면 진입 중. 실제 판정은 cm_zones 테스트에서 따로 확인한다."""

    def locate(self, bbox):
        x, y = (bbox[0] + bbox[2]) / 2, bbox[3]
        if 50 <= y <= 100:
            return (1, True) if 0 <= x < 50 else (2, True) if 60 <= x < 110 else (None, False)
        if 0 <= y < 50 and 0 <= x < 50:
            return 1, False
        return None, False


ZONES = FakeZones()


# --- plate ---

@pytest.mark.parametrize("raw, expected", [
    ("12가3456", "12가3456"),
    ("12가 3456", "12가3456"),
    ("12-가-3456", "12가3456"),
    ("123가4567", "123가4567"),
    ("서울12가3456", "서울12가3456"),
    ("I2가34S6", "12가3456"),   # OCR이 1→I, 5→S로 읽은 경우
    ("O1나2B34", "01나2834"),
])
def test_normalize_plate(raw, expected):
    assert normalize_plate(raw) == expected


@pytest.mark.parametrize("raw", ["", "12가345", "가3456", "1234567", "12AB3456", "hello"])
def test_normalize_plate_rejects(raw):
    assert normalize_plate(raw) is None


# --- stabilizer ---

def obs(plate="12가3456", line=1, is_line=True, t=0.0):
    return Observation(plate, line, is_line, t)


def feed(stab, n, t0=0.0, dt=0.1, **kw):
    out = []
    for i in range(n):
        t = t0 + i * dt
        out += stab.update([obs(t=t, **kw)], t)
    return out


def test_reports_once_after_stable_frames():
    stab = Stabilizer(stable_frames=5, window=2.0, resend_interval=30.0)
    reports = feed(stab, 4)
    assert reports == []
    reports = feed(stab, 20, t0=0.4)
    assert reports == [Report("12가3456", 1, True, "new")]


def test_noisy_ocr_misread_is_ignored():
    stab = Stabilizer(stable_frames=5)
    assert stab.update([obs(plate="12가3458")], 0.0) == []  # 한 번 잘못 읽음
    reports = feed(stab, 10, t0=0.1)
    assert [r.car_num for r in reports] == ["12가3456"]


def test_reports_again_when_state_changes():
    stab = Stabilizer(stable_frames=3, window=1.0)
    r1 = feed(stab, 5, is_line=False)  # 진입 구역
    r2 = feed(stab, 15, t0=1.0, is_line=True)  # 정지 구역으로 들어옴
    assert [(r.is_line, r.reason) for r in r1 + r2] == [(False, "new"), (True, "changed")]


def test_state_change_is_reported_within_stable_frames():
    stab = Stabilizer(stable_frames=5, window=2.0)
    feed(stab, 20, is_line=False)  # 2초 동안 진입 구역
    reports = feed(stab, 5, t0=2.0, is_line=True)  # 정지 구역 5프레임
    assert [(r.is_line, r.reason) for r in reports] == [(True, "changed")]


def test_flickering_on_zone_border_is_not_reported():
    stab = Stabilizer(stable_frames=3, window=2.0)
    out = []
    for i in range(10):
        out += stab.update([obs(t=i * 0.1, is_line=i % 2 == 0)], i * 0.1)
    assert out == []


def test_resend_interval():
    stab = Stabilizer(stable_frames=3, window=1.0, resend_interval=5.0, forget_after=100)
    reports = feed(stab, 70, dt=0.1)  # 0~6.9초
    assert [r.reason for r in reports] == ["new", "resend"]


def test_forgets_car_that_left_and_reports_leave_once():
    stab = Stabilizer(stable_frames=3, window=1.0, forget_after=3.0)
    assert len(feed(stab, 5)) == 1
    assert stab.update([], 2.0) == []  # 잠깐 가려짐: 아직 이탈 아님
    assert stab.update([], 10.0) == [Report("12가3456", 1, False, "left")]  # 오래 안 보임
    assert stab.update([], 11.0) == []  # 한 번만
    assert [r.reason for r in feed(stab, 5, t0=20.0)] == ["new"]  # 다시 오면 새 방문


def test_unsent_misread_disappearing_is_not_reported():
    stab = Stabilizer(stable_frames=5, forget_after=3.0)
    stab.update([obs(plate="12가3458")], 0.0)  # 확정 전 오독
    assert stab.update([], 10.0) == []


def test_sent_misread_is_reported_left_when_correct_plate_takes_over():
    stab = Stabilizer(stable_frames=3, window=1.0, forget_after=3.0)
    feed(stab, 5, plate="12가3458")  # 오독이 확정돼 서버에 등록됨
    reports = feed(stab, 60, t0=0.5)  # 이후 올바른 번호만 읽힘
    assert ("12가3458", "left") in [(r.car_num, r.reason) for r in reports]


# --- pipeline ---

class FakeDetector:
    def __init__(self, detections):
        self.detections = detections

    def detect(self, frame):
        return self.detections


class FakeReader:
    def __init__(self, text, conf=0.9):
        self.text, self.conf = text, conf

    def read(self, crop):
        return self.text, self.conf


class FakeSender:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def send(self, report):
        if self.fail:
            raise RuntimeError("server down")
        self.calls.append(report)
        return {"success": True, "message": "created", "status": "ready"}


def det(bbox=(10, 60, 40, 90), conf=0.9, vehicle=None):
    return PlateDetection(plate_bbox=bbox, confidence=conf, crop="crop", vehicle_bbox=vehicle)


def make(dets, text="12가 3456", ocr_conf=0.9, sender=None):
    return Pipeline(FakeDetector(dets), FakeReader(text, ocr_conf), ZONES, Stabilizer(stable_frames=3),
                    sender, min_det_conf=0.5, min_ocr_conf=0.4)


def run(p, frames):
    out = []
    for i in range(frames):
        out.append(p.process(None, i * 0.1))
    return out


def test_pipeline_sends_put_car_once_stable():
    sender = FakeSender()
    run(make([det()], sender=sender), 10)
    assert sender.calls == [Report("12가3456", 1, True, "new")]


def test_pipeline_uses_vehicle_bbox_for_line():
    sender = FakeSender()
    # 번호판 박스는 구역 밖이지만 차량 박스 아래쪽은 2번 정지 구역
    run(make([det(bbox=(200, 0, 210, 5), vehicle=(70, 60, 100, 95))], sender=sender), 5)
    assert [(r.line_num, r.is_line) for r in sender.calls] == [(2, True)]


@pytest.mark.parametrize("kwargs, reason", [
    ({"dets": [det(conf=0.3)]}, "low_det_conf"),
    ({"dets": [det()], "ocr_conf": 0.1}, "low_ocr_conf"),
    ({"dets": [det()], "text": "abc"}, "bad_format"),
    ({"dets": [det(bbox=(200, 200, 220, 220))]}, "outside_zone"),
])
def test_pipeline_skips(kwargs, reason):
    sender = FakeSender()
    results = run(make(sender=sender, **kwargs), 5)
    assert results[-1].readings[0].skipped == reason
    assert sender.calls == []


def test_pipeline_dry_run_and_server_failure_keep_running():
    dry = run(make([det()], sender=None), 5)
    assert any(s for r in dry for s in r.sent)
    failing = run(make([det()], sender=FakeSender(fail=True)), 5)
    errors = [e for r in failing for (_, _, e) in r.sent if e]
    assert errors and set(errors) == {"server down"}   # 실패해도 계속 돌고, 실패하면 다음 확정 때 다시 시도


# --- config ---

def test_load_example_config():
    cfg = load_config("config.example.json")
    assert cfg.car_model_path.endswith("car_yolo11s_occ.pt") and cfg.ocr_model_dir.endswith("plate_ocr_ppocrv5_ft")
    assert [z.line_num for z in cfg.cm_lines] == [1, 2]
    assert cfg.resend_interval == 0 and cfg.window == 2.0 and cfg.min_ratio == 0.75
    assert isinstance(cfg.zones(), CmZones)


def test_config_rejects_bad_line(tmp_path):
    p = tmp_path / "c.json"
    line = {"outer": [[0, 0], [1, 0], [1, 1], [0, 1]], "width_cm": 16, "length_cm": 24}
    p.write_text(json.dumps({"cm_lines": [dict(line, line_num=3)]}), encoding="utf-8")
    with pytest.raises(ValueError, match="line_num"):
        load_config(p)
    p.write_text(json.dumps({"cm_lines": [dict(line, line_num=1)], "typo_key": 1}), encoding="utf-8")
    with pytest.raises(ValueError, match="알 수 없는 설정"):
        load_config(p)
    p.write_text(json.dumps({}), encoding="utf-8")
    with pytest.raises(ValueError, match="cm_lines"):
        load_config(p)


def test_pipeline_sends_leave_after_car_disappears():
    sender = FakeSender()
    p = make([det()], sender=sender)
    run(p, 10)
    p.detector.detections = []
    p.process(None, 30.0)
    assert [r.reason for r in sender.calls] == ["new", "left"]


# --- 차량 추적: 번호판이 가려져도 차 박스가 보이면 이탈이 아니다 ---

from robo_shot_vision.interfaces import FrameDetections  # noqa: E402
from robo_shot_vision.tracker import VehicleTracker, iou  # noqa: E402

CAR = (10, 40, 45, 90)  # 1번 라인 정지 구역 안 (아래쪽 가운데가 기준점)
PLATE = (20, 70, 35, 80)


class SceneDetector:
    """장면을 바꿔 가며 쓰는 가짜 검출기."""

    def __init__(self):
        self.plates, self.vehicles = [], []

    def show(self, car=True, plate=True):
        self.vehicles = [CAR] if car else []
        self.plates = [det(PLATE, vehicle=CAR if car else None)] if plate else []

    def detect(self, frame):
        return FrameDetections(plates=self.plates, vehicles=self.vehicles)


def scene_pipeline(sender, reader=None):
    d = SceneDetector()
    p = Pipeline(d, reader or FakeReader("12가 3456"), ZONES, Stabilizer(stable_frames=3, forget_after=15.0),
                 sender, tracker=VehicleTracker(ttl=5.0, min_votes=3))
    return p, d


def play(p, t0, t1, dt=0.5):
    t = t0
    while t < t1:
        p.process(None, t)
        t += dt


def test_iou():
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0


def test_hidden_plate_with_visible_car_is_not_reported_left():
    sender = FakeSender()
    p, d = scene_pipeline(sender)
    d.show(car=True, plate=True)
    play(p, 0, 3)  # 번호판이 보여 진입 보고
    d.show(car=True, plate=False)  # 번호판만 가려짐 (앞차에 가림)
    play(p, 3, 60)  # 57초 동안 가려져 있어도
    assert "left" not in [r.reason for r in sender.calls]
    assert sender.calls[0] == Report("12가3456", 1, True, "new")


def test_car_box_gone_is_reported_left():
    sender = FakeSender()
    p, d = scene_pipeline(sender)
    d.show(car=True, plate=True)
    play(p, 0, 3)
    d.show(car=True, plate=False)
    play(p, 3, 20)
    d.show(car=False, plate=False)  # 차도 안 보임 → 실제로 나감
    play(p, 20, 40)
    assert [r.reason for r in sender.calls if r.reason in ("new", "left")] == ["new", "left"]


def test_misread_does_not_become_the_cars_plate():
    class FlakyReader:
        def __init__(self):
            self.n = 0

        def read(self, crop):
            self.n += 1
            return ("12가 3458" if self.n == 2 else "12가 3456"), 0.9  # 두 번째만 오독

    sender = FakeSender()
    p, d = scene_pipeline(sender, FlakyReader())
    d.show(car=True, plate=True)
    play(p, 0, 3)
    track = p.tracker.tracks[0]
    assert track.plate(3) == "12가3456"


def test_plate_only_model_still_works():
    sender = FakeSender()
    run(make([det()], sender=sender), 10)  # list만 돌려주는 검출기
    assert sender.calls == [Report("12가3456", 1, True, "new")]


# --- cm 판정 · 멈춤 확인 (FUEL:ON 구성) ---


CM = CmZones([CmLine(1, outer=[(0, 0), (160, 0), (160, 240), (0, 240)], width_cm=16, length_cm=24)])  # 1px = 0.1cm


@pytest.mark.parametrize("bbox, expected", [
    ((30, 60, 130, 200), (1, True)),     # 앞 4cm·뒤 6cm·좌우 3cm 여유 → 정상
    ((30, 100, 130, 250), (1, False)),   # 앞 범퍼가 바깥 선을 1cm 넘음 → 과진입
    ((30, 20, 130, 130), (1, False)),    # 앞 범퍼 13cm → 뒤 범퍼 -1cm, 선 밖 (미진입)
    ((500, 500, 600, 600), (None, False)),
])
def test_cm_zones_locate(bbox, expected):
    assert CM.locate(bbox) == expected


def test_min_ratio_tolerates_flicker():
    stab = Stabilizer(stable_frames=4, window=2.0, min_ratio=0.75)
    out = []
    for i, ok in enumerate([True, True, False, True, True]):
        out += stab.update([obs(t=i * 0.1, is_line=ok)], i * 0.1)
    assert [(r.is_line, r.reason) for r in out] == [(True, "new")]


def test_still_px_blocks_moving_car():
    stab = Stabilizer(stable_frames=4, window=2.0, still_px=5)
    moving = [Observation("12가3456", 1, True, i * 0.1, bbox=(10 * i, 0, 10 * i + 50, 50)) for i in range(6)]
    assert [r for ob in moving for r in stab.update([ob], ob.t)] == []
    still = [Observation("12가3456", 1, True, 1 + i * 0.1, bbox=(60, 0, 110, 50)) for i in range(6)]
    assert [r.reason for ob in still for r in stab.update([ob], ob.t)] == ["new"]


def test_zone_finder_finds_two_tape_frames():
    import numpy as np
    cv2 = pytest.importorskip("cv2")
    from robo_shot_vision.zone_finder import find_zones
    img = np.full((720, 1280, 3), (90, 150, 200), np.uint8)            # 나무색 바탕 (BGR)
    for (x1, y1, x2, y2) in ((500, 200, 760, 340), (480, 420, 820, 690)):
        cv2.rectangle(img, (x1, y1), (x2, y2), (255, 255, 255), 22)     # 흰 테이프 테두리
    q = find_zones(img, expect=2)
    assert q is not None and len(q) == 2
    assert q[0][0][1] < q[1][0][1]                                       # 위쪽(먼 구역)이 1번
    assert abs(q[0][0][0] - 489) < 8 and abs(q[0][0][1] - 189) < 8      # 바깥 모서리 ≈ 테두리 바깥


def test_time_based_confirm_needs_two_seconds_regardless_of_fps():
    for fps in (10, 30):
        stab = Stabilizer(stable_frames=5, window=2.0, min_ratio=0.75, min_span=1.8)
        out = []
        for i in range(int(fps * 3)):
            t = i / fps
            out += [(t, r) for r in stab.update([obs(t=t)], t)]
        assert out and 1.75 <= out[0][0] <= 1.9      # 약 1.8~2초 뒤에 처음 확정 (fps 와 상관없이)


def test_no_periodic_resend_when_interval_zero():
    stab = Stabilizer(stable_frames=3, window=1.0, resend_interval=0, forget_after=100)
    assert [r.reason for r in feed(stab, 100, dt=0.1)] == ["new"]          # 10초 동안 같은 상태 → 한 번만


def test_failed_send_is_retried():
    stab = Stabilizer(stable_frames=3, window=1.0, resend_interval=0, forget_after=100)
    first = feed(stab, 5)
    assert [r.reason for r in first] == ["new"]
    stab.mark_failed("12가3456")                                            # 서버 꺼져서 실패
    assert [r.reason for r in feed(stab, 3, t0=0.5)] == ["new"]             # 다음 확정 때 다시 보냄


def test_car_without_plate_is_shown_but_not_sent():
    from robo_shot_vision.interfaces import FrameDetections

    class OnlyCar:
        def detect(self, frame):
            return FrameDetections(plates=[], vehicles=[(70, 60, 100, 95)])   # 차만 있고 번호판 없음

    sender = FakeSender()
    p = Pipeline(OnlyCar(), FakeReader("12가3456"), ZONES, Stabilizer(stable_frames=3), sender)
    res = run(p, 10)
    assert res[-1].no_plate and res[-1].no_plate[0][1:] == (2, True)   # 화면에는 2번 라인 IN 으로 보임
    assert sender.calls == []                                          # 번호가 없으니 서버로는 안 보냄


# --- 코드 리뷰(PR #14) 반영 ---

def test_failed_send_waits_for_new_confirmation_window():
    """서버가 꺼져 있어도 매 프레임 재전송하지 않고, 확정 규칙을 다시 만족해야 재전송."""
    stab = Stabilizer(stable_frames=3, window=1.0, resend_interval=0, forget_after=100, min_span=0.5)
    out = []
    for i in range(30):
        t = i * 0.1
        rs = stab.update([obs(t=t)], t)
        for r in rs:
            out.append((t, r.reason))
            stab.mark_failed(r.car_num)                 # 보낼 때마다 실패
    gaps = [b[0] - a[0] for a, b in zip(out, out[1:])]
    assert len(out) >= 2 and min(gaps) >= 0.5 - 1e-9   # 재시도 간격 ≥ min_span (매 프레임 아님)


def test_leave_is_still_reported_when_change_failed():
    """첫 보고는 성공, 상태 변경 보고가 실패한 뒤 차가 사라져도 left 를 보낸다."""
    stab = Stabilizer(stable_frames=3, window=1.0, resend_interval=0, forget_after=2.0)
    assert [r.reason for r in feed(stab, 5, is_line=True)] == ["new"]            # 성공
    changed = feed(stab, 5, t0=0.5, is_line=False)
    assert [r.reason for r in changed] == ["changed"]
    stab.mark_failed("12가3456")                                                 # 변경 보고 실패
    left = stab.update([], 10.0)
    assert [r.reason for r in left] == ["left"]


def test_failed_first_report_does_not_send_leave():
    stab = Stabilizer(stable_frames=3, window=1.0, resend_interval=0, forget_after=2.0)
    assert [r.reason for r in feed(stab, 5)] == ["new"]
    stab.mark_failed("12가3456")                       # 서버가 이 차를 모름
    assert stab.update([], 10.0) == []                 # 이탈 보고 없음


def test_moving_car_is_not_confirmed_even_when_approach():
    stab = Stabilizer(stable_frames=4, window=2.0, still_px=5)
    moving = [Observation("12가3456", 1, False, i * 0.1, bbox=(10 * i, 0, 10 * i + 50, 50)) for i in range(8)]
    assert [r for ob in moving for r in stab.update([ob], ob.t)] == []


def test_cm_zone_prefers_line_with_normal_stop():
    z = CmZones([CmLine(1, outer=[(0, 0), (160, 0), (160, 320), (0, 320)], width_cm=16, length_cm=32),
                 CmLine(2, outer=[(20, 320), (180, 320), (180, 640), (20, 640)], width_cm=16, length_cm=32)])
    assert z.locate((30, 330, 130, 470)) == (2, True)


def test_cm_zone_car_fully_past_is_outside():
    assert CM.locate((30, 500, 130, 640)) == (None, False)


def test_neighbor_plate_is_not_assigned_and_duplicates_removed():
    from robo_shot_vision.two_stage_detector import _center_in, dedupe_plates
    car_a, car_b = (0, 0, 100, 100), (110, 0, 210, 100)
    plate_b = (140, 80, 180, 95)
    assert not _center_in(plate_b, car_a) and _center_in(plate_b, car_b)
    # 같은 번호판이 두 차에 붙은 경우 → 번호판이 더 안쪽에 있는 차(B) 하나만
    dets = [PlateDetection(plate_bbox=plate_b, confidence=0.9, crop="c", vehicle_bbox=(0, 0, 150, 100)),
            PlateDetection(plate_bbox=plate_b, confidence=0.8, crop="c", vehicle_bbox=car_b)]
    kept = dedupe_plates(dets)
    assert len(kept) == 1 and kept[0].vehicle_bbox == car_b


def test_zone_finder_45_degree_does_not_crash():
    import numpy as np
    cv2 = pytest.importorskip("cv2")
    from robo_shot_vision.zone_finder import find_zones
    img = np.full((720, 1280, 3), (90, 150, 200), np.uint8)
    diamond = np.array([[640, 100], [900, 360], [640, 620], [380, 360]], np.int32)
    cv2.polylines(img, [diamond], True, (255, 255, 255), 22)
    find_zones(img, expect=2)     # 예외 없이 None 또는 목록


# --- 맞춤 광고용 스냅샷 ---

def make_snap(dets, encoder, sender):
    return Pipeline(FakeDetector(dets), FakeReader("12가 3456"), ZONES, Stabilizer(stable_frames=3),
                    sender, min_det_conf=0.5, min_ocr_conf=0.4, snapshot_encoder=encoder)


def test_snapshot_attached_only_to_stopped_report():
    sender, frames = FakeSender(), []
    p = make_snap([det(vehicle=(5, 55, 45, 95))], lambda f: frames.append(f) or b"jpg", sender)
    for i in range(10):
        p.process(f"frame{i}", i * 0.1)
    assert sender.calls == [Report("12가3456", 1, True, "new")]
    assert sender.calls[0].snapshot == b"jpg" and sender.calls[0].bbox == (5, 55, 45, 95)   # 차 박스
    assert len(frames) == 1                       # 확정 때 1장만 만듦


def test_plate_only_box_is_not_sent_as_car_bbox():
    sender = FakeSender()
    p = make_snap([det()], lambda f: b"jpg", sender)          # 차 박스 없음 (번호판만)
    for i in range(10):
        p.process("frame", i * 0.1)
    assert sender.calls[0].snapshot == b"jpg" and sender.calls[0].bbox is None   # 사진은 보내고 자르기는 안 함


def test_no_snapshot_while_approaching():
    sender = FakeSender()
    p = make_snap([det(bbox=(10, 10, 40, 40))], lambda f: b"jpg", sender)   # 1번 진입 구역 (is_line=False)
    for i in range(10):
        p.process("frame", i * 0.1)
    assert sender.calls == [Report("12가3456", 1, False, "new")]
    assert sender.calls[0].snapshot is None


def test_snapshot_failure_still_reports():
    sender = FakeSender()

    def broken(frame):
        raise RuntimeError("encode fail")

    p = make_snap([det()], broken, sender)
    for i in range(10):
        p.process("frame", i * 0.1)
    assert sender.calls == [Report("12가3456", 1, True, "new")] and sender.calls[0].snapshot is None


def test_report_bbox_is_from_current_frame_not_majority_state():
    """다수결로 '정차'가 확정돼도, 사진(지금 프레임)과 맞는 지금 박스를 보낸다."""
    stab = Stabilizer(stable_frames=3, window=2.0, resend_interval=0)
    obs = [Observation("12가3456", 1, True, t / 10, bbox=(10, 60, 40, 90), car_bbox=(5, 55, 45, 95)) for t in range(3)]
    stab.update(obs[:2], 0.1)
    moved = Observation("12가3456", 1, True, 0.2, bbox=(12, 60, 42, 90), car_bbox=(7, 55, 47, 95))
    reports = stab.update([moved], 0.2)
    assert reports and reports[0].bbox == (7, 55, 47, 95)


def test_report_bbox_none_when_car_not_seen_this_frame():
    """확정되는 프레임에 이 차 관측이 없으면 (예전 박스 대신) None."""
    stab = Stabilizer(stable_frames=3, window=2.0, resend_interval=0)
    obs = [Observation("12가3456", 1, True, t / 10, bbox=(10, 60, 40, 90), car_bbox=(5, 55, 45, 95)) for t in range(3)]
    reports = stab.update(obs, 0.25)          # 마지막 관측 0.2초, 지금 0.25초 프레임엔 이 차 없음
    assert reports == [Report("12가3456", 1, True, "new")] and reports[0].bbox is None
