"""설정 파일(JSON) 읽기. 예시는 config.example.json."""

import json
from dataclasses import dataclass, field
from pathlib import Path

from robo_shot_vision.cm_zones import CmLine, CmZones


@dataclass
class Config:
    server_url: str = "http://localhost:8000"   # 웹서버 주소 (다른 PC면 http://<서버IP>:8000)
    source: str | int = "/dev/video2"           # 웹캠(/dev/videoN 또는 번호), 영상 파일, rtsp:// 주소

    # 모델 (models/ 폴더)
    car_model_path: str = "models/car_yolo11s_occ.pt"          # ① 차 검출 (ambulance / police_car)
    plate_model_path: str = "models/plate_yolo11s_crop320.pt"  # ② 차 박스 안에서 번호판 검출
    ocr_model_dir: str = "models/plate_ocr_ppocrv5_ft"         # ③ 번호 읽기 (추가 학습 PP-OCRv5 + 형식 제약)
    ocr_python: str = ".venv-ocr/bin/python"                   # Paddle 환경 python (YOLO 환경과 분리)
    device: str | None = None  # None=자동, "cpu", "0"(GPU)

    # 판단 기준
    min_det_conf: float = 0.25      # 번호판 검출 최소 신뢰도
    min_ocr_conf: float = 0.5       # 번호 읽기 최소 신뢰도
    window: float = 2.0             # 확정에 보는 시간(초)
    min_span: float | None = 1.8    # 판정이 이만큼(초) 쌓여야 확정
    min_ratio: float = 0.75         # window 안 판정 중 이 비율 이상 같아야 확정
    stable_frames: int = 10         # 확정에 필요한 최소 판정 수
    still_px: float | None = 5.0    # is_line=True 는 박스가 이만큼(px) 이하로 멈춰 있을 때만
    resend_interval: float = 0.0    # 같은 상태 다시 보내기 간격(초). 0 = 상태가 바뀔 때만 보냄
    forget_after: float = 15.0      # 번호판도 차 박스도 이 시간 안 보이면 이탈(leave) 보고

    # 맞춤 광고: 정차 확정(is_line=True) 때 그 순간 화면 1장을 PUT /car 에 같이 보냄 (snapshot_b64 + car_bbox)
    send_snapshot: bool = True
    snapshot_quality: int = 85      # JPEG 품질 (1280x720 기준 약 100~200KB)

    # 차량 추적 (번호판이 가려져도 차 박스로 같은 차를 이어 감지)
    track_iou: float = 0.3
    track_ttl: float = 5.0
    track_min_votes: int = 3        # 같은 번호가 이만큼 읽혀야 '이 차의 번호'

    # 주유 라인 (cm 판정): 테이프 바깥 4점 + 실측 치수
    cm_lines: list[CmLine] = field(default_factory=list)
    auto_zones: bool = True             # 시작할 때 흰 테이프를 찾아 좌표를 자동으로 맞춤
    zone_recheck_sec: float = 10.0      # 구역이 비어 있을 때 다시 찾는 간격
    zone_max_shift_px: float = 40.0     # 이보다 많이 움직이면 갱신하지 않고 경고

    def zones(self) -> CmZones:
        return CmZones(self.cm_lines)


def _cm_line(d: dict) -> CmLine:
    if d.get("line_num") not in (1, 2):
        raise ValueError(f"line_num은 1 또는 2여야 합니다: {d}")
    if len(d.get("outer", [])) != 4:
        raise ValueError(f"{d['line_num']}번 라인 outer 는 테이프 바깥 4점(뒤-왼, 뒤-오, 앞-오, 앞-왼)이어야 합니다.")
    return CmLine(line_num=d["line_num"], outer=[tuple(p) for p in d["outer"]], width_cm=d["width_cm"],
                  length_cm=d["length_cm"], car_length_cm=d.get("car_length_cm", 14.0),
                  margin_cm=d.get("margin_cm", 0.3), name=d.get("name", ""))


def load_config(path: str | Path) -> Config:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    raw.pop("_comment", None)
    cm_lines = [_cm_line(z) for z in raw.pop("cm_lines", [])]
    if not cm_lines:
        raise ValueError("cm_lines(주유 라인)가 최소 1개 필요합니다.")
    unknown = set(raw) - set(Config.__dataclass_fields__)
    if unknown:
        raise ValueError(f"알 수 없는 설정: {sorted(unknown)}")
    cfg = Config(**raw, cm_lines=cm_lines)
    if isinstance(cfg.source, str) and cfg.source.isdigit():
        cfg.source = int(cfg.source)
    return cfg
