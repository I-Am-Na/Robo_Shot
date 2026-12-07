"""손목 AI 1단: 주유 부품 13클래스 검출 → wrist_yolo11s_v13.pt

1) 기본 모델 v5: COCO YOLO11s 에서 100에폭 학습.
   optimizer·학습률은 EXP-27b (optimizer × lr0, seed 반복) 결과 AdamW · lr0 0.001 확정.
   모델은 EXP-28 에서 6종 비교 후 YOLO11s 선택.
2) v7 → v13: 로봇으로 못 잡는 장면을 더 찍어 데이터에 추가하고,
   직전 모델에서 이어서 파인튜닝 (학습률을 절반 0.0005 로 낮춰 20에폭).
결과: v13 테스트 P 0.992 · R 0.987 · mAP50 0.993
"""
import sys
from ultralytics import YOLO

COMMON = dict(imgsz=960, batch=16, optimizer="AdamW", seed=42, deterministic=True, patience=0)


def train_base():
    """v5: 처음부터 (COCO 사전학습) 100에폭"""
    YOLO("weights/yolo11s.pt").train(
        data="wrist/dataset/full_v5_nohandle/data.yaml",
        epochs=100, lr0=0.001, **COMMON,
        project="runs/wrist_v5", name="yolo11s",
    )


def finetune(prev, new):
    """직전 모델(prev) + 새로 찍은 장면 → 새 버전(new), 20에폭"""
    YOLO(f"models/wrist_yolo11s_{prev}.pt").train(
        data=f"wrist/dataset/ft_{new}/data.yaml",
        epochs=20, lr0=0.0005, **COMMON,
        project="runs/wrist_ft", name=new,
    )


if __name__ == "__main__":
    # 사용: python train_wrist.py base      → v5
    #       python train_wrist.py v12 v13   → v12 에서 v13 이어 학습
    if sys.argv[1] == "base":
        train_base()
    else:
        finetune(sys.argv[1], sys.argv[2])
