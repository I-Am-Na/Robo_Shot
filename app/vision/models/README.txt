여기에 모델 3개를 둡니다.

  car_yolo11s_occ.pt          ① 차 검출 (ambulance / police_car). YOLO11s, COCO 사전학습 → 우리 차 사진으로 추가 학습 (19MB)
  plate_yolo11s_crop320.pt    ② 번호판 검출 (차 박스를 잘라 넣음). YOLO11s, COCO 사전학습 → 추가 학습 (19MB)
  plate_ocr_ppocrv5_ft/       ③ 번호 읽기. korean_PP-OCRv5_mobile_rec → 우리 번호판으로 추가 학습 (inference.json/.pdiparams/.yml, 14MB)

경로는 config.json 의 car_model_path / plate_model_path / ocr_model_dir 로 바꿀 수 있습니다.
