"""실행: python -m robo_shot_vision --config config.json [--source 0] [--show] [--dry-run]

C270 관제 카메라 → ① 차 YOLO → ② 차 박스 안 번호판 YOLO → ③ 추가 학습 OCR(형식 제약)
→ cm 정차 판정 → 2초 확정 → 웹서버 PUT /car (이탈은 PUT /car/{번호}/leave)

--show     화면에 라인 구역·검출 박스·판단 결과를 그려서 보여준다 (q로 종료)
--dry-run  서버에 보내지 않고 보낼 내용만 출력한다
"""

import argparse
import logging
import time

from robo_shot_vision.config import Config, load_config
from robo_shot_vision.pipeline import FrameResult, Pipeline
from robo_shot_vision.server_client import ServerClient
from robo_shot_vision.tracker import VehicleTracker
from robo_shot_vision.stabilizer import Stabilizer

logger = logging.getLogger("robo_shot_vision")


_INSTALL_HINT = "필요한 라이브러리가 없습니다: {e}\n  → cd app/vision && pip install -r requirements.txt"


def build_detector(cfg: Config):
    from pathlib import Path

    for m in (cfg.car_model_path, cfg.plate_model_path):
        if not Path(m).exists():
            raise SystemExit(f"모델 파일이 없습니다: {m}\n  → README 의 '모델 넣기'를 확인하세요.")
    try:
        from robo_shot_vision.two_stage_detector import TwoStageDetector

        return TwoStageDetector(cfg.car_model_path, cfg.plate_model_path, device=cfg.device)
    except ImportError as e:
        raise SystemExit(_INSTALL_HINT.format(e=e)) from e


def build_reader(cfg: Config):
    from robo_shot_vision.paddle_reader import PaddlePlateReader

    return PaddlePlateReader(cfg.ocr_model_dir, cfg.ocr_python)


def build_pipeline(cfg: Config, dry_run: bool) -> Pipeline:
    return Pipeline(
        detector=build_detector(cfg),
        reader=build_reader(cfg),
        zones=cfg.zones(),
        stabilizer=Stabilizer(cfg.stable_frames, cfg.window, cfg.resend_interval, cfg.forget_after,
                              min_ratio=cfg.min_ratio, still_px=cfg.still_px, min_span=cfg.min_span),
        sender=None if dry_run else ServerClient(cfg.server_url),
        min_det_conf=cfg.min_det_conf,
        min_ocr_conf=cfg.min_ocr_conf,
        tracker=VehicleTracker(cfg.track_iou, cfg.track_ttl, cfg.track_min_votes),
        snapshot_encoder=jpeg_encoder(cfg.snapshot_quality) if cfg.send_snapshot else None,
    )


def jpeg_encoder(quality: int):
    """정차 확정 순간 화면 → JPEG 바이트 (맞춤 광고용 스냅샷)."""
    import cv2

    def encode(frame) -> bytes | None:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
        return buf.tobytes() if ok else None

    return encode


def draw(frame, cfg: Config, result: FrameResult):
    import cv2
    import numpy as np

    for z in cfg.cm_lines:   # cm 판정 구역: 테이프 바깥 선
        cv2.polylines(frame, [np.array(z.outer, np.int32)], True, (0, 200, 0), 2)
        cv2.putText(frame, f"LINE {z.line_num}", tuple(map(int, z.outer[0])), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2)
    for r in result.readings:
        x1, y1, x2, y2 = map(int, r.detection.plate_bbox)
        ok = r.skipped is None
        color = (0, 255, 0) if ok and r.is_line else (0, 200, 255) if ok else (0, 0, 255)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
        # cv2.putText은 한글을 못 그려서 영문/숫자로 표시
        label = (f"L{r.line_num} {'IN' if r.is_line else 'APPROACH'} {r.detection.confidence:.2f}"
                 if ok else f"{r.skipped} {r.detection.confidence:.2f}")
        cv2.putText(frame, label, (x1, max(15, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
        if r.detection.vehicle_bbox:
            vx1, vy1, vx2, vy2 = map(int, r.detection.vehicle_bbox)
            cv2.rectangle(frame, (vx1, vy1), (vx2, vy2), (255, 150, 0), 1)
    for (x1, y1, x2, y2), _plate, line_num, is_line in result.tracked:
        # 번호판은 가려졌지만 차 박스로 이어서 추적 중
        cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), (255, 150, 0), 2)
        cv2.putText(frame, f"L{line_num} {'IN' if is_line else 'APPROACH'} TRACKED", (int(x1), max(15, int(y1) - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 150, 0), 1)
    for (x1, y1, x2, y2), line_num, is_line in result.no_plate:
        # 차는 찾았지만 번호판을 못 읽음 (옆모습·가려짐 등) → 서버로는 안 보냄
        where = f"L{line_num} {'IN' if is_line else 'APPROACH'}" if line_num else "OUTSIDE"
        cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), (170, 170, 170), 2)
        cv2.putText(frame, f"NO PLATE {where}", (int(x1), max(15, int(y1) - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (170, 170, 170), 2)
    return frame


class AutoZones:
    """흰 테이프 구역 자동 찾기. 시작할 때 1번 + 구역이 비어 있을 때 zone_recheck_sec 마다."""

    def __init__(self, cfg: Config, pipeline: Pipeline):
        self.cfg, self.pipeline, self.last = cfg, pipeline, 0.0

    def _apply(self, quads):
        from robo_shot_vision.cm_zones import CmLine, CmZones

        new = [CmLine(line_num=z.line_num, outer=[tuple(p) for p in q], width_cm=z.width_cm, length_cm=z.length_cm,
                      car_length_cm=z.car_length_cm, margin_cm=z.margin_cm, name=z.name)
               for z, q in zip(sorted(self.cfg.cm_lines, key=lambda z: z.line_num), quads)]
        self.cfg.cm_lines = new
        self.pipeline.zones = CmZones(new)

    def at_start(self, frame) -> None:
        from robo_shot_vision.zone_finder import find_zones, max_shift

        quads = find_zones(frame, expect=len(self.cfg.cm_lines))
        if quads is None:
            logger.warning("구역 자동 찾기 실패 (차·손이 구역에 있거나 테이프가 가려짐) → config 의 좌표를 그대로 씀")
            return
        old = [z.outer for z in sorted(self.cfg.cm_lines, key=lambda z: z.line_num)]
        logger.info("구역 자동 찾기 성공: config 대비 최대 %.0fpx 이동 → 새 좌표 사용 %s",
                    max(max_shift(a, b) for a, b in zip(old, quads)), quads)
        self._apply(quads)

    def recheck(self, frame, now: float) -> None:
        from robo_shot_vision.zone_finder import find_zones, max_shift

        if now - self.last < self.cfg.zone_recheck_sec:
            return
        self.last = now
        quads = find_zones(frame, expect=len(self.cfg.cm_lines))
        if quads is None:
            return
        old = [z.outer for z in sorted(self.cfg.cm_lines, key=lambda z: z.line_num)]
        shift = max(max_shift(a, b) for a, b in zip(old, quads))
        if shift > self.cfg.zone_max_shift_px:
            logger.warning("카메라가 많이 움직인 것 같아요 (구역 %.0fpx 이동). 차를 빼고 프로그램을 다시 시작하세요.", shift)
        elif shift > 2:
            logger.info("구역 조금 이동 (%.0fpx) → 새 좌표로 갱신", shift)
            self._apply(quads)


def main() -> None:
    parser = argparse.ArgumentParser(description="Robo_Shot 차량 진입 감지 → PUT /car")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--source", help="설정의 source 대신 사용 (웹캠 번호/영상 파일/rtsp)")
    parser.add_argument("--show", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    cfg = load_config(args.config)
    if args.source is not None:
        cfg.source = int(args.source) if args.source.isdigit() else args.source

    import cv2

    pipeline = build_pipeline(cfg, args.dry_run)
    webcam = isinstance(cfg.source, int) or str(cfg.source).startswith("/dev/video")
    cap = cv2.VideoCapture(cfg.source, cv2.CAP_V4L2) if webcam else cv2.VideoCapture(cfg.source)
    if webcam:
        # 웹캠: 구역 좌표가 1280x720 기준이므로 해상도를 맞춘다 (기본값은 보통 640x480)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        cap.set(cv2.CAP_PROP_FPS, 30)
    if not cap.isOpened():
        raise SystemExit(f"영상을 열 수 없습니다: {cfg.source}")
    logger.info("시작: source=%s server=%s dry_run=%s", cfg.source, cfg.server_url, args.dry_run)
    auto = AutoZones(cfg, pipeline) if cfg.auto_zones else None
    first = None
    if auto:
        if webcam:
            for _ in range(15):      # 웹캠만: 노출이 안정될 때까지 몇 장 버림
                cap.read()
        ok, frame = cap.read()
        if ok:
            auto.at_start(frame)
            if not webcam:
                first = frame        # 영상 파일은 이 프레임도 검사한다 (버리지 않음)

    try:
        while True:
            if first is not None:
                ok, frame, first = True, first, None
            else:
                ok, frame = cap.read()
            if not ok:
                logger.info("영상 끝 또는 프레임 없음")
                break
            result = pipeline.process(frame, time.monotonic())
            if auto and not result.readings and not result.tracked and not result.no_plate:   # 화면에 차가 없을 때만 구역 다시 확인
                auto.recheck(frame, time.monotonic())
            for report, response, error in result.sent:
                if error:
                    logger.warning("전송 실패 %s: %s", report, error)
                elif response is None:
                    logger.info("[dry-run] %s %s %s번 라인 is_line=%s (%s)", "leave" if report.reason == "left" else "PUT /car",
                                report.car_num, report.line_num, report.is_line, report.reason)
                else:
                    logger.info("PUT /car %s %s번 라인 is_line=%s (%s)%s → %s, status=%s",
                                report.car_num, report.line_num, report.is_line, report.reason,
                                f" + 사진 {len(report.snapshot) // 1024}KB" if report.snapshot else "",
                                response.get("message"), response.get("status"))
            if args.show:
                cv2.imshow("robo_shot_vision", draw(frame, cfg, result))
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        if args.show:
            cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
