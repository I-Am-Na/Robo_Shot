"""프레임 1장 처리: 검출 → OCR → 형식 보정 → 라인 판단 → 확정 → 서버 전송(진입 PUT /car, 이탈 PUT /car/{번호}/leave).

모델·카메라·HTTP와 분리되어 있어서 가짜 detector/reader/client로 테스트한다.
"""

import dataclasses
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from robo_shot_vision.cm_zones import CmZones
from robo_shot_vision.interfaces import FrameDetections, PlateDetection, PlateDetector, PlateReader
from robo_shot_vision.plate import normalize_plate
from robo_shot_vision.stabilizer import Observation, Report, Stabilizer
from robo_shot_vision.tracker import Track, VehicleTracker

logger = logging.getLogger(__name__)


class VisitSender(Protocol):
    def send(self, report: Report) -> dict: ...


@dataclass
class Reading:
    """화면 표시용: 검출 1개를 어떻게 판단했는지."""

    detection: PlateDetection
    raw_text: str | None = None
    plate: str | None = None
    ocr_conf: float = 0.0
    line_num: int | None = None
    is_line: bool = False
    skipped: str | None = None  # 버린 이유


@dataclass
class FrameResult:
    readings: list[Reading] = field(default_factory=list)
    # 번호판은 못 읽었지만 차량 추적으로 이어서 보고한 차량: (차량 박스, 번호, 라인, is_line)
    tracked: list[tuple[tuple, str, int, bool]] = field(default_factory=list)
    # 차는 보이는데 번호를 모르는 차 (화면 표시용, 서버로는 안 보냄): (차량 박스, 라인 | None, is_line)
    no_plate: list[tuple[tuple, int | None, bool]] = field(default_factory=list)
    reports: list[Report] = field(default_factory=list)
    sent: list[tuple[Report, dict | None, str | None]] = field(default_factory=list)  # (report, 응답, 에러)


class Pipeline:
    def __init__(
        self,
        detector: PlateDetector,
        reader: PlateReader,
        zones: CmZones,
        stabilizer: Stabilizer,
        sender: VisitSender | None,
        min_det_conf: float = 0.5,
        min_ocr_conf: float = 0.4,
        tracker: VehicleTracker | None = None,
        snapshot_encoder: Callable[[Any], bytes | None] | None = None,
    ):
        self.detector = detector
        self.reader = reader
        self.zones = zones
        self.stabilizer = stabilizer
        self.sender = sender  # None이면 dry-run (서버에 보내지 않음)
        self.min_det_conf = min_det_conf
        self.min_ocr_conf = min_ocr_conf
        self.tracker = tracker or VehicleTracker()
        # 정차 확정(is_line=True) 보고에 그 순간 화면 1장을 붙임 → 서버가 맞춤 광고 분석 (None = 안 붙임)
        self.snapshot_encoder = snapshot_encoder

    def process(self, frame: Any, now: float) -> FrameResult:
        result = FrameResult()
        observations: list[Observation] = []

        found = self.detector.detect(frame)
        if isinstance(found, FrameDetections):
            plates, vehicles = found.plates, found.vehicles
        else:  # 번호판만 학습한 모델: 차량 추적 없이
            plates, vehicles = found, []
        tracks = self.tracker.update(vehicles, now)
        read_tracks: set[int] = set()

        for det in plates:
            r = Reading(detection=det)
            result.readings.append(r)
            if det.confidence < self.min_det_conf:
                r.skipped = "low_det_conf"
                continue

            r.raw_text, r.ocr_conf = self.reader.read(det.crop)
            if r.ocr_conf < self.min_ocr_conf:
                r.skipped = "low_ocr_conf"
                continue
            r.plate = normalize_plate(r.raw_text)
            if r.plate is None:
                r.skipped = "bad_format"
                continue

            r.line_num, r.is_line = self.zones.locate(det.vehicle_bbox or det.plate_bbox)
            if r.line_num is None:
                r.skipped = "outside_zone"
                continue
            observations.append(Observation(r.plate, r.line_num, r.is_line, now, bbox=det.vehicle_bbox or det.plate_bbox,
                                            car_bbox=det.vehicle_bbox))
            track = self._track_of(det, vehicles, tracks)
            if track is not None:
                track.votes[r.plate] += 1
                read_tracks.add(track.id)

        # 번호판이 가려진 차: 차 박스가 보이는 동안은 이 차의 번호로 위치를 계속 보고한다
        for track in tracks:
            if track.id in read_tracks:
                continue
            plate = track.plate(self.tracker.min_votes)
            if plate is None:
                line_num, is_line = self.zones.locate(track.bbox)
                result.no_plate.append((track.bbox, line_num, is_line))   # 화면에만 표시
                continue
            line_num, is_line = self.zones.locate(track.bbox)
            if line_num is None:
                continue
            observations.append(Observation(plate, line_num, is_line, now, bbox=track.bbox, car_bbox=track.bbox))
            result.tracked.append((track.bbox, plate, line_num, is_line))

        result.reports = [self._with_snapshot(r, frame) for r in self.stabilizer.update(observations, now)]
        for report in result.reports:
            if self.sender is None:
                result.sent.append((report, None, None))
                continue
            try:
                result.sent.append((report, self.sender.send(report), None))
            except Exception as e:  # 서버 오류가 나도 영상 처리는 계속한다
                logger.warning("서버 전송 실패: %s", e)
                if report.reason != "left" and hasattr(self.stabilizer, "mark_failed"):
                    self.stabilizer.mark_failed(report.car_num)   # 다음 확정 때 다시 보냄
                result.sent.append((report, None, str(e)))
        return result

    def _with_snapshot(self, report: Report, frame: Any) -> Report:
        """정차 확정 보고에만 화면 1장(JPEG)을 붙인다. 실패해도 보고는 그대로 보낸다."""
        if self.snapshot_encoder is None or not report.is_line or report.reason == "left":
            return report
        try:
            jpg = self.snapshot_encoder(frame)
        except Exception as e:  # noqa: BLE001 - 사진 실패가 정차 보고를 막으면 안 됨
            logger.warning("스냅샷 만들기 실패 (사진 없이 보냄): %s", e)
            return report
        return dataclasses.replace(report, snapshot=jpg) if jpg else report

    @staticmethod
    def _track_of(det: PlateDetection, vehicles: list, tracks: list[Track]) -> Track | None:
        """번호판이 속한 차량 박스의 추적."""
        if det.vehicle_bbox is None:
            return None
        for box, track in zip(vehicles, tracks):
            if box == det.vehicle_bbox:
                return track
        return None
