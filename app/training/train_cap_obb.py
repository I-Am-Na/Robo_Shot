"""손목 AI 2단: 캡 손잡이 회전 박스(OBB) → cap_handle_obb_v2.pt

일반 박스는 기울기를 모르므로 YOLO11s-OBB 로 손잡이 막대의 각도·중심을 학습.
로봇이 이 각도만큼 그리퍼를 돌려 캡을 잡는다.
1) v1: COCO-OBB 사전학습 yolo11s-obb 에서 100에폭 (손목 확정 설정 AdamW · lr0 0.001)
2) v2: 사진을 더해 v1 에서 이어 파인튜닝 (lr0 0.0005 · 40에폭)
결과(v2 테스트): 각도 오차 평균 1.7° · 중심 오차 2.0px
"""
from ultralytics import YOLO

COMMON = dict(imgsz=960, batch=8, optimizer="AdamW", seed=42, deterministic=True, patience=0)

# v1
YOLO("yolo11s-obb.pt").train(
    data="wrist/dataset/capobb_v1/data.yaml", epochs=100, lr0=0.001, **COMMON,
    project="runs/wrist_capobb", name="v1",
)
# v2 (v1 에서 이어서)
YOLO("runs/wrist_capobb/v1/weights/best.pt").train(
    data="wrist/dataset/capobb_v2/data.yaml", epochs=40, lr0=0.0005, **COMMON,
    project="runs/wrist_capobb", name="v2",
)
