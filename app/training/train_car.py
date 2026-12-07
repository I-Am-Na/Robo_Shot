"""관제 1단계: 차량 검출 (구급차 / 경찰차 2클래스) → car_yolo11s_occ.pt

COCO 로 미리 학습된 YOLO11s 를 우리 관제 카메라 데이터로 파인튜닝.
optimizer·학습률은 EXP-04 (SGD/MuSGD/Adam/AdamW × lr0 3개 × seed 반복) 결과로
AdamW · lr0 0.001 이 가장 높고 안정적이라 확정. 입력 크기는 EXP-05 에서 960 확정.
결과: 에폭 83 · val F1 0.980 (P 0.994 · R 0.967) · mAP50-95 0.931
"""
from ultralytics import YOLO

model = YOLO("weights/yolo11s.pt")               # COCO 사전학습 가중치에서 시작
model.train(
    data="surveillance/dataset/v2occ/data.yaml",  # 가림 장면 포함, 영상 단위로 train/val 분리
    epochs=100,
    imgsz=960,
    batch=16,
    optimizer="AdamW",
    lr0=0.001,
    seed=123,
    deterministic=True,
    project="runs/occ", name="v2occ_s123",
)
