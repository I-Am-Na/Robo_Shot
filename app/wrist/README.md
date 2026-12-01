# 손목 AI (D435i 주유 부품 검출)

로봇 손목의 RealSense D435i **컬러 영상**으로 주유 부품을 찾는 YOLO 모델입니다.
Depth 는 학습에 쓰지 않고, 검출 뒤 **박스 위치를 카메라 기준 3D 좌표(mm)로 바꾸는 데**만 씁니다.

## 파일

| 파일 | 내용 |
|---|---|
| `models/wrist_yolo11s_v4.pt` | 최종 모델 (YOLO11s, 13개 클래스, 입력 960px, 19MB) |

필요 라이브러리: `ultralytics`, `pyrealsense2`, `numpy`

## 클래스 (13개)

| id | 이름 | 로봇 조작점 |
|---|---|---|
| 0 | fuel_door_closed | |
| 1 | fuel_door_open | |
| 2 | fuel_cap_attached | ✓ 꽂힌 캡 |
| 3 | fuel_cap_detached | ✓ 빠진 캡 |
| 4 | cap_holder | |
| 5 | fuel_cap_on_holder | ✓ 거치된 캡 |
| 6 | fuel_inlet | ✓ 주유구 |
| 7 | fuel_nozzle | |
| 8 | nozzle_spout | ✓ 노즐 끝 |
| 9 | nozzle_holder | |
| 10 | door_push_point | ✓ 주유구 문 누르는 곳 |
| 11 | holder_slot | ✓ 주유기 거치대 홈 |
| 12 | nozzle_grip | ✓ 노즐 손잡이 (파란 부분) |

노즐 핸들(nozzle_handle)은 경계가 모호해 제외했습니다. 큰 박스(fuel_nozzle 등)의 중심은 조작점이 아니므로 grip·spout 를 쓰세요.

## 사용 방법

1. **D435i 설정**: 컬러·Depth 모두 1280×720, 30fps. Depth 를 컬러에 정렬(`rs.align(rs.stream.color)`).
2. **검출**: `YOLO("models/wrist_yolo11s_v4.pt").predict(color, imgsz=960, conf=0.4)`
3. **박스 중심** `(u, v) = ((x1+x2)/2, (y1+y2)/2)` (px)
4. **거리 z(mm)**: 박스 **가운데 30% 영역**의 Depth 중앙값. 한 점만 쓰면 금속 반사로 생긴 구멍(0)·튀는 값에 걸립니다.
   50mm 미만·3000mm 초과 값은 버리고, 남은 값이 5개 미만이면 "깊이 없음" → 다시 측정.
5. **3D 좌표**: `rs2_deproject_pixel_to_point(컬러 intrinsics, [u, v], z)` → `(X, Y, Z)` mm

```python
import numpy as np, pyrealsense2 as rs
from ultralytics import YOLO

model = YOLO("models/wrist_yolo11s_v4.pt")
pipe, cfg = rs.pipeline(), rs.config()
cfg.enable_stream(rs.stream.color, 1280, 720, rs.format.bgr8, 30)
cfg.enable_stream(rs.stream.depth, 1280, 720, rs.format.z16, 30)
prof = pipe.start(cfg)
scale = prof.get_device().first_depth_sensor().get_depth_scale() * 1000.0   # → mm
intr = prof.get_stream(rs.stream.color).as_video_stream_profile().get_intrinsics()
align = rs.align(rs.stream.color)

f = align.process(pipe.wait_for_frames())
color = np.asanyarray(f.get_color_frame().get_data())
depth = np.asanyarray(f.get_depth_frame().get_data()).astype(np.float32) * scale

r = model.predict(color, imgsz=960, conf=0.4, verbose=False)[0]
for (x1, y1, x2, y2), c in zip(r.boxes.xyxy.tolist(), r.boxes.cls.int().tolist()):
    u, v = (x1 + x2) / 2, (y1 + y2) / 2
    hw, hh = (x2 - x1) * 0.15, (y2 - y1) * 0.15                        # 가운데 30%
    patch = depth[int(v - hh):int(v + hh) + 1, int(u - hw):int(u + hw) + 1]
    patch = patch[(patch > 50) & (patch < 3000)]
    if patch.size < 5:
        continue                                                          # 깊이 없음 → 다시 측정
    X, Y, Z = rs.rs2_deproject_pixel_to_point(intr, [u, v], float(np.median(patch)))
    print(model.names[c], X, Y, Z)
```

## 좌표계

RealSense 컬러 카메라 광학 좌표계: **X 오른쪽+, Y 아래+, Z 앞+**, 단위 mm.
로봇 베이스 좌표로 바꾸려면 **Hand-Eye 보정(카메라→툴 변환, 예: `cv2.calibrateHandEye`)** 이 따로 필요합니다.

## 여러 프레임 (권장)

- **로봇이 멈춘 뒤 볼 때**: 같은 클래스가 최근 **5프레임 중 3번 이상** 검출되면 확정, 위치(u, v, z)는 **5프레임 중앙값** (30fps 에서 약 0.17초).
- **움직이는 중에는 쓰지 마세요**: 이전 위치가 섞여 좌표가 뒤처집니다 (중심이 8px 넘게 움직이면 기록을 비우고 새로 시작).
- 근거: 녹화 영상의 카메라가 멈춘 구간 353개에서 2D 중심 흔들림은 원래 1px 안팎이고 5프레임 중앙값으로 약 20~30% 줄어요
  (door_push_point 0.42 → 0.28px, nozzle_grip 1.08 → 0.85px). 주된 효과는 가끔 놓치거나 잘못 잡는 프레임을 거르는 것과,
  금속 반사로 잘 튀는 Depth(z) 안정입니다.

## 성능 (테스트 432장, 학습·선정에 쓰지 않은 사진으로 1회 평가)

| mAP50 | mAP50-95 | F1 | 놓침 / 오탐 | 중심 오차 평균 |
|---|---|---|---|---|
| 0.992 | 0.877 | 0.991 | 12 / 18 (전체 1,447개 중) | 2.39 px (30cm 거리에서 약 0.8mm) |

클래스별 mAP50-95: 커버·캡·주유구 0.90~0.96, nozzle_holder 0.92, door_push_point 0.84, nozzle_grip 0.81, nozzle_spout 0.79, holder_slot 0.77, fuel_nozzle 0.75.

학습: COCO 사전학습 YOLO11s → 손목 영상 15개 2,891장 (학습 2,025 / 검증 434 / 테스트 432, 영상 시간 구간 분리),
AdamW lr0 0.001, 100에폭, 960px, seed 42.

## 주의

- D435i 는 약 28cm 보다 가까우면 Depth 가 잘 안 나옵니다.
- 화면상 "꽂힘·거치됨"으로 보여도 실제 체결 성공을 보장하지는 않습니다 (로봇 쪽 확인 필요).
- 캡 손잡이 각도(두 손가락 그리퍼용)는 모델에 없습니다. 필요하면 캡 박스 안을 OpenCV(직선·모서리 방향)로 계산하는 방법을 권장합니다.
