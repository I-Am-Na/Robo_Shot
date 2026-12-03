# Robo_Shot Vision — 주차 관제

> 주차 관제용 비전입니다 (관제 카메라 C270). 로봇 손목 카메라로 주유 커버·캡·주유구·주유기를 찾는 **주유 동작 비전은 별도**입니다.

관제 카메라(C270) 영상으로 **차량·번호판을 인식하고, 주유 라인에 바르게 정차했는지 cm 단위로 판정**해서 웹서버에 보냅니다.

```
카메라 프레임 (1280×720)
  → ① 차 검출 YOLO11s          구급차(ambulance) / 경찰차(police_car) 박스
  → ② 번호판 검출 YOLO11s       차 박스를 잘라서 그 안에서 번호판
  → ③ 번호 읽기 PP-OCRv5        추가 학습 + 형식 제약(숫자 2~3 + 한글 + 숫자 4)
  → cm 정차 판정                테이프 바깥 선에서 앞·뒤·좌·우 0.3cm 이상 안쪽이면 정상
  → 2초 확정                    2초 동안 같은 판정 75% 이상 + 차가 멈춰 있음
  → 서버 전송 (HTTP)            진입·상태 변경: PUT /car   /   이탈: PUT /car/{번호}/leave
                                정차 확정이면 그 순간 화면 1장 + 차 박스를 같이 보냄 (맞춤 광고)
```

## 폴더 구조

```
app/vision/
├── README.md
├── config.example.json        설정 예시 → config.json 으로 복사해서 사용
├── requirements.txt           비전 환경 (.venv): YOLO·OpenCV
├── requirements-ocr.txt       OCR 환경 (.venv-ocr): Paddle
├── models/                    모델 3개 (models/README.txt)
├── robo_shot_vision/
│   ├── __main__.py            실행: 카메라 루프·화면 표시·구역 자동 찾기
│   ├── config.py              설정 읽기
│   ├── two_stage_detector.py  ① 차 → ② 번호판 (2단계 검출)
│   ├── paddle_reader.py       ③ OCR 도우미 프로세스 연결
│   ├── ocr_worker.py          ③ OCR 도우미 (Paddle 환경에서 실행)
│   ├── plate_ocr.py           ③ 추가 학습 OCR + 형식 제약 디코딩
│   ├── plate.py               번호판 형식 검사 (12가3456)
│   ├── cm_zones.py            cm 정차 판정 (화면 → 실측 cm 변환)
│   ├── zone_finder.py         흰 테이프 구역 자동 찾기
│   ├── tracker.py             차량 추적 (번호판이 가려져도 같은 차로 기억)
│   ├── stabilizer.py          2초 확정·전송 시점·이탈 판단
│   ├── pipeline.py            위 단계 연결
│   ├── server_client.py       웹서버 HTTP 전송
│   └── interfaces.py, geometry.py
└── tests/                     테스트 (모델·카메라 없이 동작)
```

## 설치 (처음 한 번)

**1. 비전 환경 (.venv)** — 저장소 맨 위에서
```bash
./setup.sh vision
```

**2. OCR 환경 (.venv-ocr)** — YOLO(PyTorch)와 충돌을 피하려고 따로 만듭니다.
```bash
cd app/vision
python3 -m venv .venv-ocr
.venv-ocr/bin/pip install paddlepaddle-gpu==3.3.1 -i https://www.paddlepaddle.org.cn/packages/stable/cu129/
.venv-ocr/bin/pip install -r requirements-ocr.txt
```
- RTX 50 계열이 아니면 그 GPU·CUDA 에 맞는 `paddlepaddle-gpu`, GPU 가 없으면 `paddlepaddle` (CPU).

**3. 모델** — 확정 모델 3개는 **저장소에 함께 들어 있습니다** (`models/`, 설명은 `models/README.txt`). 따로 받을 필요 없음.
| 파일 | 역할 |
|---|---|
| `car_yolo11s_occ.pt` | ① 차 검출 |
| `plate_yolo11s_crop320.pt` | ② 번호판 검출 |
| `plate_ocr_ppocrv5_ft/` (`inference.json`, `.pdiparams`, `.yml`) | ③ 번호 읽기 |

**4. 설정 파일**
```bash
cp config.example.json config.json
```
| 항목 | 바꿀 값 |
|---|---|
| `source` | 카메라 (`v4l2-ctl --list-devices` 로 확인, 예: `/dev/video2`), 영상 파일 경로도 가능 |
| `server_url` | 웹서버 주소. 같은 PC면 `http://localhost:8000`, 다른 PC면 `http://<서버IP>:8000` |
| `ocr_python` | 2번에서 만든 `.venv-ocr/bin/python` (기본값 그대로면 OK) |
| `cm_lines` | 주유 라인 1·2 의 **테이프 바깥 실측 치수**(`width_cm`, `length_cm`). 화면 좌표(`outer`)는 자동으로 찾음 |

## 실행

```bash
cd app/vision
env -u PYTHONPATH .venv/bin/python -m robo_shot_vision --config config.json --show
```
- **구역(테이프)에 차·사람이 없을 때 시작**하세요. 시작할 때 흰 테이프를 찾아 라인 좌표를 맞춥니다 (로그: `구역 자동 찾기 성공`).
- 서버로 보내지 않고 확인만: 끝에 `--dry-run`
- 영상 파일로 시험: `--source 영상.mp4`
- `env -u PYTHONPATH` 는 ROS 를 source 한 터미널에서 패키지가 섞이지 않게 합니다.

**서버 연결 확인** (다른 PC 서버면 주소를 바꿔서)
```bash
curl http://localhost:8000/car
```

## 화면 표시

| 표시 | 뜻 | 서버 전송 |
|---|---|---|
| `L1 IN` / `L2 IN` | 번호를 읽었고 라인에 정상 정차 | `is_line=true` |
| `L1 APPROACH` | 라인 안이지만 과진입·미진입·좌우 치우침 | `is_line=false` |
| `… TRACKED` (주황) | 번호판이 가려졌지만 들어올 때 읽은 번호로 추적 중 | 그 번호로 보냄 |
| `NO PLATE …` (회색) | 차는 찾았지만 번호를 모름 (옆모습 등) | 안 보냄 |
| 초록 사각형 `LINE 1/2` | 주유 라인 (테이프 바깥 선) | — |

## 판정·전송 규칙

| 항목 | 규칙 |
|---|---|
| 정상 정차 | 차의 앞·뒤·좌·우가 테이프 바깥 선에서 **0.3cm 이상 안쪽** (앞 범퍼 = 박스 아래 변, 뒤 = 앞 − 차 길이 14cm) |
| 확정 | **2초** 동안 같은 판정 **75% 이상** + 박스가 5px 이하로 멈춰 있음 |
| 보내는 때 | 처음 확정 · 판정이 바뀔 때 (같은 상태는 다시 안 보냄, `resend_interval: 0`) |
| 실패하면 | 다음 확정 때(약 2초 뒤) 다시 보냄. 비전은 계속 돎 |
| 이탈 | 번호판도 차 박스도 **15초** 안 보이면 `PUT /car/{번호}/leave` |
| 광고용 사진 | 정차 확정(`is_line=true`) 보고에만 그 순간 화면 1장(JPEG)을 `snapshot_b64`, 차 박스를 `car_bbox` 로 같이 보냄 → 서버가 맞춤 광고 분석. 끄려면 `"send_snapshot": false` |
| 차량 | 카메라 쪽(앞면)으로 들어오는 차. 들어올 때 같은 번호를 3번 이상 읽으면 그 차의 번호로 기억 |
| 구역 | 시작할 때 자동으로 찾음. 실행 중 구역이 비면 10초마다 다시 확인 (40px 넘게 움직이면 경고 → 재시작) |

## 테스트

```bash
cd app/vision
env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q
```

## 안 될 때

| 증상 | 확인 |
|---|---|
| 초록 라인이 테이프와 안 맞음 | 카메라가 움직였음 → 구역을 비우고 다시 실행 (자동으로 다시 찾음) |
| `구역 자동 찾기 실패` | 시작할 때 테이프가 가려짐 → 차·손을 빼고 다시 실행 |
| 화면이 640×480 / 라인이 엉뚱함 | `source` 가 `/dev/videoN` 인지 (웹캠은 1280×720 MJPG 로 엶) |
| `OCR 환경 python 이 없습니다` | 설치 2번 (`.venv-ocr`) |
| `서버 전송 실패 … timed out` | `server_url`, 서버가 켜져 있는지, 다른 PC면 같은 네트워크·`--host 0.0.0.0`·방화벽 |
| 차가 안 잡힘 / `NO PLATE` 만 뜸 | 번호판이 카메라에 보이게 앞면으로 들어오는지 |

## 구역 손으로 찍기 (자동 찾기가 안 맞을 때)

흰 테이프 자동 찾기가 실패하거나 라인이 테이프와 어긋나면, 화면에서 직접 찍어 `config.json` 에 저장할 수 있습니다.

```bash
cd app/vision
env -u PYTHONPATH .venv/bin/python -m robo_shot_vision.pick_zones                       # config 의 source 카메라
env -u PYTHONPATH .venv/bin/python -m robo_shot_vision.pick_zones --source sample.jpg   # 사진/영상 파일
```

- 라인마다 테이프 **바깥 모서리 4점**: 뒤-왼 → 뒤-오 → 앞-오 → 앞-왼 (화면 왼쪽위 → 오른쪽위 → 오른쪽아래 → 왼쪽아래), LINE 1 → LINE 2 순서
- 마우스 왼쪽 클릭 = 점 추가 · `r` = 마지막 점 지우기 · Enter/Space = 저장 · `q`/ESC = 저장 안 하고 끝
- 회색 선 = 지금 config 좌표, 분홍 선 = 새로 찍은 좌표
- 저장하면 `cm_lines` 의 `outer` 가 바뀌고 `auto_zones` 가 `false` 가 됩니다 (실행할 때 찍은 좌표를 그대로 사용). 자동 찾기로 돌아가려면 `"auto_zones": true`. 저장해도 자동 찾기를 유지하려면 `--keep-auto`.
- 웹캠·사진은 실행 해상도와 같은 **1280×720** 이어야 저장됩니다 (다르면 구역이 어긋나므로 거부). 영상 파일은 그 영상의 해상도 그대로 찍습니다.
- 같은 점을 두 번 찍는 등 사각형이 아니면 저장하지 않고 기존 `config.json` 을 그대로 둡니다.
