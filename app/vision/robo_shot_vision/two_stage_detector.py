"""2단계 검출: 차 YOLO → 차 박스 안에서 번호판 YOLO.

  models/car_yolo11s_adamw.pt      : 차 (AMB 구급차 / POL 경찰차), imgsz 960
  models/plate_yolo11s_crop320.pt  : 번호판 (차 crop 입력), imgsz 320

차 박스를 10% 넓혀 잘라 번호판을 찾고, 차마다 가장 확실한 번호판 1개를 쓴다.
라인 판단은 차 박스(vehicle_bbox)로 한다.
측정 (FUEL:ON EXP-13, val): 2단계 F1 0.966 · 한 프레임 약 10ms (RTX 5080)
"""

from typing import Any

from robo_shot_vision.interfaces import FrameDetections, PlateDetection


class TwoStageDetector:
    def __init__(self, car_model: str, plate_model: str, device: str | None = None,
                 car_conf: float = 0.4, plate_conf: float = 0.25, car_imgsz: int = 960, plate_imgsz: int = 320,
                 crop_pad_px: int = 4):
        from ultralytics import YOLO  # 무거운 라이브러리라 실제 사용 시에만 불러온다

        self.car = YOLO(car_model)
        self.plate = YOLO(plate_model)
        self.device = device
        self.car_conf, self.plate_conf = car_conf, plate_conf
        self.car_imgsz, self.plate_imgsz = car_imgsz, plate_imgsz
        self.pad = crop_pad_px

    def detect(self, frame: Any) -> FrameDetections:
        """번호판 + 모든 차 박스 (번호판이 가려진 차도 vehicles 에 들어가 팀의 차량 추적에 쓰임)"""
        H, W = frame.shape[:2]
        r = self.car.predict(frame, imgsz=self.car_imgsz, conf=self.car_conf, device=self.device, verbose=False)[0]
        out, vehicles = [], []
        for (x1, y1, x2, y2), c in zip(r.boxes.xyxy.tolist(), r.boxes.cls.tolist()):
            vehicles.append((x1, y1, x2, y2))
            pw, ph = (x2 - x1) * 0.1, (y2 - y1) * 0.1
            a, b = max(0, int(x1 - pw)), max(0, int(y1 - ph))
            cc, d = min(W, int(x2 + pw)), min(H, int(y2 + ph))
            q = self.plate.predict(frame[b:d, a:cc], imgsz=self.plate_imgsz, conf=self.plate_conf,
                                   device=self.device, verbose=False)[0]
            # 넓힌 crop 에는 옆 차 번호판이 들어올 수 있으므로, 가운데가 이 차 박스 안인 번호판 중 가장 확실한 것만
            best = None
            for (u, v, w, z), cf in zip(q.boxes.xyxy.tolist(), q.boxes.conf.tolist()):
                pb = (u + a, v + b, w + a, z + b)
                if _center_in(pb, (x1, y1, x2, y2)) and (best is None or cf > best[1]):
                    best = (pb, float(cf))
            if best is None:
                continue
            pb, cf = best
            crop = frame[max(0, int(pb[1]) - self.pad):min(H, int(pb[3]) + self.pad),
                         max(0, int(pb[0]) - self.pad):min(W, int(pb[2]) + self.pad)]
            out.append(PlateDetection(plate_bbox=pb, confidence=cf, crop=crop,
                                      vehicle_bbox=(x1, y1, x2, y2), vehicle_class=self.car.names[int(c)]))
        out = dedupe_plates(out)
        return FrameDetections(plates=out, vehicles=vehicles)


def _center_in(inner, outer) -> bool:
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]


def _iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0])); iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def dedupe_plates(dets: list[PlateDetection], iou: float = 0.5) -> list[PlateDetection]:
    """같은 번호판(박스가 iou 이상 겹침)이 두 차량에 붙으면, 번호판 가운데가 더 안쪽에 있는 차 하나에만 남긴다."""
    def depth(d):   # 번호판 가운데가 차 박스 가장자리에서 얼마나 안쪽인지 (클수록 그 차의 번호판)
        cx, cy = (d.plate_bbox[0] + d.plate_bbox[2]) / 2, (d.plate_bbox[1] + d.plate_bbox[3]) / 2
        x1, y1, x2, y2 = d.vehicle_bbox
        return min(cx - x1, x2 - cx, cy - y1, y2 - cy)

    keep: list[PlateDetection] = []
    for d in sorted(dets, key=lambda d: (-depth(d), -d.confidence)):
        if all(_iou(d.plate_bbox, k.plate_bbox) < iou for k in keep):
            keep.append(d)
    return keep
