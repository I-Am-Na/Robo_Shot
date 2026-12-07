# AI 모델 학습 코드

저장소의 모델(`app/vision/models/`, `app/wrist/models/`)을 학습한 코드입니다.
모두 사전학습 모델에서 시작해 우리 데이터로 **파인튜닝**했습니다. 데이터셋·가중치는 용량 때문에 올리지 않았습니다.

| 파일 | 모델 | 시작 모델 | 설정 |
|---|---|---|---|
| `train_car.py` | 관제 차량 검출 `car_yolo11s_occ.pt` | YOLO11s (COCO) | AdamW · lr0 0.001 · 100에폭 · 960px |
| `train_plate.py` | 관제 번호판 검출 `plate_yolo11s_crop320.pt` | YOLO11s (COCO) | 차량 crop · 100에폭 · 320px |
| `train_plate_ocr.sh` + `plate_ocr_finetune.yml` | 번호판 OCR `plate_ocr_ppocrv5_ft/` | korean_PP-OCRv5_mobile_rec | Adam · Cosine lr 0.0002 · 40에폭 |
| `train_wrist.py` | 손목 13클래스 `wrist_yolo11s_v13.pt` | YOLO11s (COCO) → v5 → … → v13 | AdamW · lr0 0.001 · 100에폭 → 이어 학습 lr0 0.0005 · 20에폭 |
| `train_cap_obb.py` | 캡 손잡이 OBB `cap_handle_obb_v2.pt` | YOLO11s-OBB | AdamW · lr0 0.001 → 이어 학습 lr0 0.0005 |

손목 3단 중 SAM 2.1 Tiny(주유구 원 중심)는 학습 없이 사전학습 모델을 그대로 사용합니다.

## optimizer · 학습률 정한 방법
- 관제 (EXP-04): SGD · MuSGD · Adam · AdamW × lr0 3개를 비교하고 seed 를 바꿔 반복 → **AdamW · lr0 0.001** 이 평균 가장 높고 안정적
- 손목 (EXP-27b): 같은 방식으로 비교 → 똑같이 **AdamW · lr0 0.001 · 100에폭**
- 이어 학습할 때는 이미 배운 것을 덜 흔들도록 학습률을 절반(0.0005)으로 낮춤

## 결과
| 모델 | 결과 |
|---|---|
| 차량 검출 | val F1 0.980 · Precision 0.994 · Recall 0.967 · mAP50-95 0.931 |
| 번호판 검출 | F1 0.966 (전체 화면 단일 방식 0.949) |
| 번호판 OCR | 한 장 0.891 → 형식 제약 디코딩 0.991 → 9장 투표 1.000 |
| 손목 13클래스 (v13) | 테스트 Precision 0.992 · Recall 0.987 · mAP50 0.993 |
| 캡 손잡이 OBB (v2) | 각도 오차 평균 1.7° · 중심 오차 2.0px |

## 실행
작업 폴더(`~/FUEL_ON_dataset`, 데이터셋 있는 곳)에서 실행합니다.
```bash
cd ~/FUEL_ON_dataset
python ~/workspace_Robo_Shot/Robo_Shot/app/training/train_car.py
python ~/workspace_Robo_Shot/Robo_Shot/app/training/train_wrist.py base       # v5
python ~/workspace_Robo_Shot/Robo_Shot/app/training/train_wrist.py v12 v13    # 이어 학습
```
