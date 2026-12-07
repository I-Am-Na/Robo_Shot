#!/bin/bash
# 관제 3단계: 번호판 글자 인식 → plate_ocr_ppocrv5_ft/
# PaddleOCR 의 한국어 인식 모델 korean_PP-OCRv5_mobile_rec 를 우리 번호판 crop 으로 파인튜닝.
# 설정: plate_ocr_finetune.yml (Adam · Cosine lr 0.0002 · warmup 2 · 40에폭 · batch 64)
# 결과: 학습에 안 쓴 영상 번호판 한 장 정확도 0.891 → 형식 제약 디코딩 0.991 → 9장 투표 1.000
cd ~/FUEL_ON_dataset/third_party/PaddleOCR
CFG=~/workspace_Robo_Shot/Robo_Shot/app/training/plate_ocr_finetune.yml
python tools/train.py -c $CFG
# 학습된 가중치 → 실행용(inference) 모델로 내보내기
python tools/export_model.py -c $CFG \
  -o Global.pretrained_model=$HOME/FUEL_ON_dataset/runs/ocr_ft/korean_v5_ft_gu/best_accuracy \
     Global.save_inference_dir=$HOME/FUEL_ON_dataset/runs/ocr_ft/korean_v5_ft_gu_infer
