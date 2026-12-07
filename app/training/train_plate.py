"""관제 2단계: 번호판 검출 (Two-Stage) → plate_yolo11s_crop320.pt

1단계에서 찾은 차량 박스를 잘라낸(crop) 사진 안에서만 번호판을 찾도록 학습.
전체 화면(1280)에서 바로 찾는 단일 방식보다 작은 번호판을 더 잘 찾음 (EXP-13: F1 0.949 → 0.966).
"""
from ultralytics import YOLO

model = YOLO("weights/yolo11s.pt")
model.train(
    data="surveillance/dataset/plate_crop_v1/data.yaml",  # 차량 crop 사진 + 번호판 1클래스
    epochs=100,
    imgsz=320,        # crop 이라 작은 입력으로 충분 → 빠름
    batch=32,
    seed=0,
    deterministic=True,
    project="runs/plate", name="crop_yolo11s_320",
)
