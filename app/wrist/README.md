# 손목 AI (D435i 주유 부품 검출)

로봇 손목의 RealSense D435i **컬러 영상**으로 주유 부품을 찾는 YOLO 모델입니다.
Depth 는 학습에 쓰지 않고, 검출 뒤 **박스 위치를 카메라 기준 3D 좌표(mm)로 바꾸는 데**만 씁니다.

## 파일

| 파일 | 내용 |
|---|---|
| `models/wrist_yolo11s_v13.pt` | 주유 부품 검출 (YOLO11s detect, 13개 클래스, 입력 960px, 19MB) — v5 + 로봇 근접 장면 + 가로로 돌아간 캡 장면 + 주유건 손잡이 근접 장면 + 뒤집힌 주유구 장면 + 열린 커버 정면 근접 장면 추가 학습 |
| `models/cap_handle_obb_v2.pt` | 캡 손잡이 바 회전 박스 (YOLO11s-obb, 1개 클래스 `cap_handle`, 입력 960px, 20MB) — 위치·각도·폭. v1 + 지느러미형 손잡이 캡 추가 학습 |

두 모델은 **따로** 씁니다 (합친 모델 아님). 캡 손잡이 모델은 캡을 잡는 단계에서만 돌리면 됩니다.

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
2. **검출**: `YOLO("models/wrist_yolo11s_v13.pt").predict(color, imgsz=960, conf=0.4)`
3. **박스 중심** `(u, v) = ((x1+x2)/2, (y1+y2)/2)` (px)
4. **거리 z(mm)**: 박스 **가운데 30% 영역**의 Depth 중앙값. 한 점만 쓰면 금속 반사로 생긴 구멍(0)·튀는 값에 걸립니다.
   50mm 미만·3000mm 초과 값은 버리고, 남은 값이 5개 미만이면 "깊이 없음" → 다시 측정.
5. **3D 좌표**: `rs2_deproject_pixel_to_point(컬러 intrinsics, [u, v], z)` → `(X, Y, Z)` mm

```python
import numpy as np, pyrealsense2 as rs
from ultralytics import YOLO

model = YOLO("models/wrist_yolo11s_v13.pt")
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

## 캡 손잡이 각도 (두 손가락 그리퍼)

캡 가운데를 가로지르는 손잡이 바를 회전 박스(OBB)로 찾습니다.

1. `wrist_yolo11s_v13.pt` 로 캡 박스(fuel_cap_attached / detached / on_holder)를 찾습니다.
2. `cap_handle_obb_v2.pt` 로 바를 찾고, **중심이 캡 박스 안에 있는 바만** 씁니다 (다른 곳 오탐 제거).
3. 회전 박스에서: **중심 = 잡는 위치**, **긴 변 방향 = 바 방향**, **짧은 변 = 바 폭(그리퍼 벌림 기준)**.
   그리퍼 손가락은 바에 **수직**으로 닫히면 됩니다 (회전각 = 바 방향 + 90°, 영상 기준 → 로봇 기준 변환은 Hand-Eye 필요).
4. 멈춘 뒤 5프레임 중앙값 사용 권장 (아래 "여러 프레임").

```python
import cv2, numpy as np
from ultralytics import YOLO
obb = YOLO("models/cap_handle_obb_v2.pt")
r = obb.predict(color, imgsz=960, conf=0.25, verbose=False)[0]
for q in r.obb.xyxyxyxy.cpu().numpy():              # 네 꼭짓점 (px)
    (cx, cy), (w, h), a = cv2.minAreaRect(q.astype(np.float32))
    if w < h: w, h, a = h, w, a + 90
    bar_deg, bar_width_px = a % 180, h                 # 바 방향(영상 기준, 0~180°), 바 폭
    # (cx, cy) 가 캡 박스 안일 때만 사용 → Depth 로 3D 변환은 위 "사용 방법" 4~5 와 같음
```

성능 (캡 사진 300장 = 학습 221 / 검증 46 / 테스트 33, 영상 시간 구간 분리, 테스트 1회 평가):

| 각도 오차 평균 / 중앙값 / 95% | 5° 이내 | 중심 오차 | 바 폭 오차 | 놓침 / 오탐 |
|---|---|---|---|---|
| 1.6° / 1.5° / 3.8° | 100% (29개) | 2.0 px | 1.3 px | 0 / 2 |

라벨 기준: 바 윗면 네 모서리, 원근으로 사다리꼴이면 가장 가까운 직사각형. 바가 절반 미만만 보이면 라벨 없음.
참고로 영상 처리 규칙(마스크 안 경계 방향)으로는 비스듬한 캡에서 각도가 틀려 학습 방식으로 바꿨습니다.

## 주유구 입구 원 (돌리기·꽂기 정렬)

추가 학습 없이 v11 박스 + SAM 마스크 + 타원 맞춤으로 입구 원을 땁니다. SAM 은 Meta 공개 모델(`sam2.1_t.pt`, 78MB)로,
`ultralytics` 가 처음 실행할 때 자동으로 내려받습니다 (오프라인 PC 면 파일을 따로 복사).

- **중심** = 돌릴 축 위치 (Depth 로 3D 변환은 "사용 방법" 4~5 와 같음)
- **긴 반지름** = 실제 원 반지름(px), **짧은/긴 반지름 비** = 정면 정도 (1 = 정면, 작을수록 비스듬)
- 비가 **0.95 이상**이 될 때까지 TCP 자세를 맞추면 입구를 정면에서 보는 상태 → 이때 다시 재서 사용
  (비스듬하면 타원 중심이 실제 원 중심과 1~2px 어긋날 수 있음). 기운 방향 = 타원 짧은 축 방향, 앞/뒤는 Depth 로 구분.

```python
import cv2, numpy as np
from ultralytics import YOLO, SAM
det, sam = YOLO("models/wrist_yolo11s_v13.pt"), SAM("sam2.1_t.pt")
r = det.predict(color, imgsz=960, conf=0.4, verbose=False)[0]
for b, c in zip(r.boxes.xyxy.tolist(), r.boxes.cls.int().tolist()):
    if det.names[c] != "fuel_inlet":
        continue
    m = sam(color, bboxes=[b], verbose=False)[0].masks.data[0].cpu().numpy().astype(np.uint8)
    cnt = max(cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=cv2.contourArea)
    (cx, cy), (d1, d2), ang = cv2.fitEllipse(cv2.convexHull(cnt))   # 안쪽 반사·그림자로 패인 곳 무시
    r_long, r_short = max(d1, d2) / 2, min(d1, d2) / 2
    ratio = r_short / r_long                                            # 0.95 이상이면 정면
```

테스트 사진 16장: 타원-마스크 겹침 0.92~0.98, 박스 중심과 차이 1~5px, SAM 포함 약 40ms (멈춘 뒤 1회).

## 언제 어떤 모델을 켜나

| 단계 | 켜는 모델 |
|---|---|
| 항상 (부품 찾기·위치) | `wrist_yolo11s_v13.pt` |
| 캡을 잡을 때 | + `cap_handle_obb_v2.pt` (손잡이 바 방향·중심·폭) |
| 주유구 입구에 맞춰 돌리거나 꽂을 때 | + SAM (`sam2.1_t.pt`, 입구 원) |

세 모델을 한꺼번에 계속 돌릴 필요는 없고, 단계에 맞춰 멈춘 뒤 필요한 것만 추가로 부르면 됩니다.

## 좌표계

RealSense 컬러 카메라 광학 좌표계: **X 오른쪽+, Y 아래+, Z 앞+**, 단위 mm.
로봇 베이스 좌표로 바꾸려면 **Hand-Eye 보정(카메라→툴 변환, 예: `cv2.calibrateHandEye`)** 이 따로 필요합니다.

## 여러 프레임 (권장)

- **로봇이 멈춘 뒤 볼 때**: 같은 클래스가 최근 **5프레임 중 3번 이상** 검출되면 확정, 위치(u, v, z)는 **5프레임 중앙값** (30fps 에서 약 0.17초).
- **움직이는 중에는 쓰지 마세요**: 이전 위치가 섞여 좌표가 뒤처집니다 (중심이 8px 넘게 움직이면 기록을 비우고 새로 시작).
- 근거: 녹화 영상의 카메라가 멈춘 구간 353개에서 2D 중심 흔들림은 원래 1px 안팎이고 5프레임 중앙값으로 약 20~30% 줄어요
  (door_push_point 0.42 → 0.28px, nozzle_grip 1.08 → 0.85px). 주된 효과는 가끔 놓치거나 잘못 잡는 프레임을 거르는 것과,
  금속 반사로 잘 튀는 Depth(z) 안정입니다.

## v11 (뒤집힌 주유구 장면 보강 — 캡을 거치대에 놓는 동작)

주유구 목업을 180° 뒤집어 놓은 상태(밑에서 접근해 캡을 거치대에 놓는 동작)는 v9 까지 학습 데이터에 없어서
열린 커버·빠진 캡·거치대(cap_holder)를 거의 못 찾았음 (mAP50 0.03~0.05).
이 장면 영상 32초에서 61장(학습 43 / 검증 9 / 테스트 9, 기존 사진 전체 포함)을 만들어 **v9 에서 이어서 20에폭**
(AdamW lr0 0.0005, 회전 증강 없음). 라벨: fuel_door_open · fuel_cap_detached · **cap_holder**(빈 걸이) · fuel_inlet(4장).
라벨은 직접 10장 → 초벌 모델 → 나머지 51장 확인 순서. (빈 걸이는 fuel_cap_on_holder(걸린 캡)와 다른 클래스.)

| 평가 | v9 | v11 |
|---|---|---|
| 뒤집힌 검증 9장 · mAP50-95 | 0.019 | **0.989** |
| 뒤집힌 테스트 9장 · mAP50-95 | 0.030 | **0.927** |
| 뒤집힌 · cap_holder / fuel_door_open / fuel_cap_detached AP50 | 0.03~0.15 / 0.06 / 0.00 | **1.0 / 1.0 / 1.0** |
| 손잡이 근접 테스트 · mAP50-95 | 0.900 | 0.905 |
| 누르는 곳 근접 8장 · mAP50-95 | 0.905 | 0.918 |
| 가로 캡 테스트 17장 · mAP50-95 | 0.697 | 0.678 (AP50 1.0 유지) |
| 기존 검증 434장 · mAP50 / mAP50-95 | 0.993 / 0.896 | 0.992 / 0.897 |

기존 fuel_cap_on_holder(걸린 캡) AP50 0.99 유지 → 뒤집힌 cap_holder 와 섞이지 않음. 새 장면 사진이 적어(9장) 수치는 참고용.

## v9 (주유건 손잡이 근접 장면 보강)

주유건을 잡으러 내려가면(손잡이 위 약 3cm, 그리퍼 35mm 열림) 파란 손잡이(nozzle_grip)가 화면 아래쪽 가운데에서
그리퍼 손가락 사이에 끼어 보이는데, v8 까지는 이 장면에서 손잡이를 자주 놓쳤음 (촬영 74장 중 33장 미검출).
로봇 손목 카메라로 손잡이 위 TCP Z 179~284mm 를 오르내리며(그리퍼 열림/닫힘 둘 다, 좌우 ±5mm) 찍은 74장
(학습 54 / 검증 11 / 테스트 9, 기존 사진 전체 포함)을 **v8 에서 이어서 20에폭** (AdamW lr0 0.0005, 회전 증강 없음).
라벨은 직접 20장 → 초벌 모델 → 나머지 54장 확인 순서.

| 평가 | v8 | v9 |
|---|---|---|
| 새 근접 검증 11장 · mAP50-95 | 0.372 | **0.946** |
| 새 근접 테스트 9장 · mAP50-95 | 0.479 | **0.900** |
| 누르는 곳 근접 8장 · door_push_point AP50 | 1.00 | 1.00 |
| 가로 캡 테스트 17장 · mAP50 | 0.997 | 0.983 |
| 기존 검증 434장 · mAP50 / mAP50-95 | 0.994 / 0.876 | 0.993 / **0.896** |

v8 의 mAP50-95 하락(0.898 → 0.876)은 회전 증강 영향으로 추정했고, 이번에 빼서 0.896 으로 회복.
새 장면 사진이 적어(9~11장) 수치는 참고용.

## v8 · OBB v2 (가로 캡 장면 보강)

로봇 그리퍼를 돌린 상태(화면이 90° 가까이 누움)에서 위로 내려다본 캡 장면을 v7 이 전혀 못 잡고(mAP50 0.08),
캡 손잡이 OBB 도 새 캡(원통 위 지느러미형 손잡이)을 거의 못 찾아서(9장 중 1~2장) 추가 학습.

- **v8**: v7 에서 이어서 20에폭 (가로 캡 영상 106장 추가, 회전 증강 ±30°)

| 평가 | v7 | v8 |
|---|---|---|
| 가로 캡 테스트 17장 · mAP50 | 0.076 | **0.997** (꽂힌 캡 0.99 / 열린 커버 1.00 / 클립 1.00) |
| 근접 장면 테스트 8장 · mAP50-95 | 0.918 | 0.919 |
| 기존 검증 434장 · mAP50 / mAP50-95 | 0.994 / 0.898 | 0.994 / 0.876 (박스 경계 정밀도 소폭 하락, 회전 증강 영향 추정) |

- **OBB v2**: OBB v1 에서 이어서 40에폭 (새 캡 손잡이 60장 추가)

| 평가 | OBB v1 | OBB v2 |
|---|---|---|
| 새 캡 테스트 9장 · 찾은 바 / 각도 오차 평균(중앙값) | 2/9 / — | **9/9 / 2.7° (1.6°)** |
| 기존 캡 검증 46장 · 찾은 바 / 각도 오차 평균 | 42/43 / 1.5° | 42/43 / 1.3° |

새 장면 사진이 적어(9~17장) 수치는 참고용.

## v7 (로봇 근접 장면 보강)

v5 는 로봇이 커버 바로 앞(약 5~12cm)까지 다가간 장면에서 누르는 곳(door_push_point)을 자주 놓쳐서,
실제 로봇 손목 카메라로 커버를 옮겨 가며 30초 찍은 55장(학습 39 / 검증 8 / 테스트 8)을 추가해
**v5 에서 이어서 20에폭**만 학습 (AdamW lr0 0.0005, 기존 학습 사진 전체 포함 → 기존 장면 유지).

| 평가 | v5 | v7 |
|---|---|---|
| 새 근접 장면 테스트 8장 · door_push_point AP50 | 0.376 | **1.000** |
| 새 근접 장면 테스트 8장 · mAP50-95 | 0.688 | **0.918** |
| 기존 검증 434장 · mAP50-95 | 0.902 | 0.898 (차이 없음 수준) |

새 장면 사진이 적어(8장) 수치는 참고용. 실제 로봇 커버 열기 시험에서 확인.

## 성능 — 주유 부품 검출 (v5 기준, 테스트 432장, 학습·선정에 쓰지 않은 사진으로 1회 평가)

평가 기준은 **로봇 조작에 쓰는 12개 클래스**입니다. 주유기 전체 몸통(fuel_nozzle) 박스는 로봇이 쓰지 않고
(잡기 = nozzle_grip, 꽂기 = nozzle_spout) 경계가 모호해 평가에서 뺐습니다 (모델은 13개 그대로 검출).

| 기준 | mAP50-95 검증 / 테스트 | mAP50 (테스트) |
|---|---|---|
| **조작점 12개 클래스** | **0.908 / 0.902** | — |
| 13개 전체 | 0.902 / 0.892 | 0.994 |

| F1 | 놓침 / 오탐 | 중심 오차 평균 |
|---|---|---|
| 0.993 | 9 / 17 (전체 1,447개 중) | 2.20 px (30cm 거리에서 약 0.7mm) |

클래스별 mAP50-95 (테스트): 커버·캡·주유구 0.91~0.97, nozzle_holder 0.92, door_push_point 0.88, nozzle_spout 0.84, nozzle_grip 0.82, holder_slot 0.82, (fuel_nozzle 0.77).

학습: COCO 사전학습 YOLO11s → 손목 영상 15개 2,891장 (학습 2,025 / 검증 434 / 테스트 432, 영상 시간 구간 분리),
AdamW lr0 0.001, 100에폭, 960px, seed 42. 경계가 애매한 클래스는 AI 예측과 크게 다른 박스 109장을 사람이 다시 확인해 정교화.

## 주의

- D435i 는 약 28cm 보다 가까우면 Depth 가 잘 안 나옵니다.
- 화면상 "꽂힘·거치됨"으로 보여도 실제 체결 성공을 보장하지는 않습니다 (로봇 쪽 확인 필요).

## v13 (열린 커버 정면 근접 장면 보강 — 커버 닫기 동작)

캡 열기 시작 자세(커버를 연 뒤)에서 손목 카메라로 본 열린 커버를 v12 는 `fuel_door_closed` 로 잘못 봤습니다.
이 장면 7장(열린 커버 `fuel_door_open` + 닫을 때 미는 곳 `door_push_point`)을 라벨링해 v12 에서 이어서 학습했습니다 (20 에포크, AdamW lr0 0.0005, 960px, 새 장면 학습 5장 ×3 / 검증 1 / 테스트 1).

| 평가 | v12 | v13 |
|---|---|---|
| 전체 테스트 486장 mAP50-95 | 0.879 | **0.884** |
| 전체 테스트 486장 mAP50 | 0.991 | **0.993** |
| 새 장면 (학습에 안 쓴 2장) | `fuel_door_closed` 로 오검출 | `fuel_door_open` 0.96 + `door_push_point` 0.78·0.84 |

새 장면은 거의 같은 위치에서 찍은 사진이라, 거리·각도가 많이 다르면 추가 확인이 필요합니다.
