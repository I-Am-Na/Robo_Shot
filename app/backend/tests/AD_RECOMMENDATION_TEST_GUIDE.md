# 맞춤형 광고 추천 · LangGraph · MySQL/ChromaDB 수동 테스트 가이드

상황 인식 맞춤형 광고 추천 기능(LangGraph Supervisor/Subgraph + MySQL `ad_product` 원본 + ChromaDB 벡터 인덱스 + `/kiosk/1` 오른쪽 `AdPanel` + TTS)을 직접 테스트하는 방법입니다.

---

## 1. 사전 실행

### 1) MySQL & 백엔드 서버 실행 (터미널 1)
```bash
cd ~/workspace/Robo_Shot/app/backend
docker compose up -d
.venv/bin/uvicorn src.main:app --reload --port 8000
```
- 서버 기동 시 `ad_product` 테이블이 자동 생성되고, 비어 있으면 `src/infrastructure/ad/seed_ads.json`(8개 품목)이 최초 1회 적재된 뒤 ChromaDB와 자동 동기화됩니다.
- 상품 이미지는 `app/backend/static/ads/images/`에 있으며, 브라우저 광고 차단 확장 프로그램(`ERR_BLOCKED_BY_CLIENT`)을 피하기 위해 프론트엔드는 `/api/media/product/<파일명>` 중립 경로로 요청합니다.

### 2) 프론트엔드 개발 서버 실행 (터미널 2)
```bash
cd ~/workspace/Robo_Shot/app/frontend
npm run dev
```
- **관리자 대시보드**: http://localhost:5173
- **1번 라인 키오스크 (오른쪽 전용 `AdPanel` 표시)**: http://localhost:5173/kiosk/1

---

## 2. 웹 UI 클릭만으로 테스트하기 (가장 간편)

1. 브라우저 창 2개를 엽니다:
   - 창 1: `http://localhost:5173` (대시보드)
   - 창 2: `http://localhost:5173/kiosk/1` (실제 고객 화면 — **화면을 한 번 클릭**해 브라우저 TTS 음성 안내를 켜둡니다)
2. 대시보드 하단의 **「차량 진입 테스트」** 패널(개발 모드 전용)에서:
   - 차량번호 입력 (예: `55나5555`)
   - **차량 사진 첨부 (선택)**: `app/backend/tests/fixtures/dummy_cars/` 안의 더미 이미지 선택
     - `ambulance.jpg` (119 구급차)
     - `police_car.jpg` (경찰차)
     - `camping_suv.jpg` (루프랙 캠핑 SUV)
     - `cargo_truck.jpg` (1톤 화물 트럭)
     - `taxi_sedan.jpg` (택시 세단)
   - **시연 날씨** 선택 (`실시간 날씨/시간`, `비 오는 오전 (12°C)`, `추운 겨울밤 (-3°C)`, `더운 여름오후 (32°C)`)
   - **진입** 클릭
3. 키오스크(`/kiosk/1`)에서 **유종·금액 선택 → 결제하기 → 결제 완료**로 넘어가면:
   - 오른쪽 전용 광고 칸(`AdPanel`)에 **상품 이미지 · 가격 · 추천 멘트**가 표시됩니다.
   - 대기(`waiting`)·주유 중(`connecting`/`fueling`) 단계에서 약 2.5초 뒤 추천 멘트 **TTS 음성**이 1회 출력됩니다.

---

## 3. CLI (`curl`)로 상세 테스트하기

### 3-1. 실제 비전 모듈 진입 흐름 시뮬레이션 (`PUT /car` + `snapshot_b64`)
```bash
cd ~/workspace/Robo_Shot

# 1) 더미 차량 이미지와 함께 1번 라인 진입 (광고 분석 백그라운드 자동 시작)
IMG_B64=$(base64 -w 0 app/backend/tests/fixtures/dummy_cars/camping_suv.jpg)
curl -X PUT http://localhost:8000/car \
  -H "Content-Type: application/json" \
  -d "{\"car_num\":\"55나5555\",\"is_line\":true,\"line_num\":1,\"snapshot_b64\":\"$IMG_B64\"}"

# 2) 결제 완료 처리 (주유 화면 전환)
curl -X PUT http://localhost:8000/car/55나5555/pay \
  -H "Content-Type: application/json" \
  -d '{"fuel_type":"휘발유","amount":50000}'

# 3) AI 분석 결과 및 추천 상품 JSON 확인
curl "http://localhost:8000/ads/recommendations/by-car/55나5555?wait=true"
```

### 3-2. 더미 차량 이미지 파일 직접 업로드 + 날씨 Override 테스트
```bash
# 날씨·시간대 강제 주입 (예: 비 오는 오전 12°C)
curl -X PUT http://localhost:8000/ads/context/override \
  -H "Content-Type: application/json" \
  -d '{"time_slot":"오전","weather_label":"비","temperature_c":12.0,"is_weekend":false}'

# 더미 차량 사진 업로드 → 추천 재실행 (키오스크 /kiosk/1 화면은 자동 갱신됨)
curl -X POST http://localhost:8000/ads/recommendations/upload \
  -F "session_id=55나5555" \
  -F "car_num=55나5555" \
  -F "line_num=1" \
  -F "file=@app/backend/tests/fixtures/dummy_cars/police_car.jpg"

# 결과 확인
curl "http://localhost:8000/ads/recommendations/by-car/55나5555?wait=true"

# 실시간 날씨/시간으로 복귀
curl -X DELETE http://localhost:8000/ads/context/override
```

### 3-3. MySQL 원본(`ad_product`) 관리 & ChromaDB 동기화 테스트

#### 1) 전체 활성 상품 목록 조회 (MySQL 원본 기준)
```bash
curl http://localhost:8000/ads/catalog
```

#### 2) 가격 수정 즉시 반영 확인 (`POST /ads/catalog/upsert`)
```bash
# ad_001(박카스 D) 가격을 1,000원 → 1,200원으로 수정
curl -X POST http://localhost:8000/ads/catalog/upsert \
  -H "Content-Type: application/json" \
  -d '{"items":[{"id":"ad_001","search_document":"박카스 D 피로회복제 비타민 에너지 음료. 심야·야간 운전, 교대 근무, 장시간 연속 운행 중 졸음 예방과 집중력 유지, 피로 회복과 활력 충전이 필요한 운전자를 위한 에너지 드링크.","product_name":"박카스 D","category":"피로회복제","price":1200,"image_url":"/static/ads/images/ad_001_energy_drink.jpg","video_url":"","ad_copy_hint":"늦은 밤 운행 피로 해소와 졸음 예방 활력 충전","fallback_tts_template":"늦은 시간까지 운행하느라 고생 많으세요. 박카스 한 병으로 피로를 풀어보세요."}]}'

# 추천 재실행 시 1,200원으로 반영됨
curl -X POST http://localhost:8000/ads/recommendations/upload \
  -F "session_id=55나5555" -F "car_num=55나5555" -F "line_num=1" \
  -F "file=@app/backend/tests/fixtures/dummy_cars/police_car.jpg"
```

#### 3) 품절/미노출 처리 즉시 제외 확인 (`PATCH /ads/catalog/{ad_id}/active`)
```bash
# ad_001 비활성화 (MySQL is_active=0 + ChromaDB 즉시 제거)
curl -X PATCH "http://localhost:8000/ads/catalog/ad_001/active?is_active=false"

# 같은 경찰차 사진으로 재추천 → 박카스 D 대신 차순위 상품이 추천됨
curl -X POST http://localhost:8000/ads/recommendations/upload \
  -F "session_id=55나5555" -F "car_num=55나5555" -F "line_num=1" \
  -F "file=@app/backend/tests/fixtures/dummy_cars/police_car.jpg"
curl "http://localhost:8000/ads/recommendations/by-car/55나5555?wait=true"

# 다시 판매 재개 (원복)
curl -X PATCH "http://localhost:8000/ads/catalog/ad_001/active?is_active=true"
```

#### 4) MySQL → ChromaDB 수동 전체 재동기화
```bash
curl -X POST http://localhost:8000/ads/catalog/sync
```

---

## 4. ROS2 패키지 포함 풀 E2E 테스트 (1~11단계 자동 진행 · 긴급 정지)

결제 완료 후 **로봇이 1~11단계 주유 동작을 보고**하면서 키오스크가 `주유구 연결(1~5)` → `주유 중(6단계, 모의 주유 금액·리터 상승)` → `연결 해제(7~11)` → `완료`로 자동 전환되고, 동시에 오른쪽 `AdPanel` 광고 + TTS · 로봇 연결 상태 · 긴급 정지까지 함께 검증할 때 사용합니다.

### 4-1. ROS2 브리지 + 시뮬레이션(더미) 로봇 실행 (터미널 3)
*(1단계의 DB · 백엔드 · 프론트엔드가 켜져 있는 상태에서 실행)*

> **실제 로봇 없이 테스트 가능**: 아래 명령은 기본으로 **내장 시뮬레이션(더미) 로봇 노드**를 함께 띄웁니다. 실제 두산 로봇팔이나 별도 시뮬레이터(Gazebo)가 없어도 더미 로봇이 1~11단계 진행 신호(`motion_seconds` 간격), 6단계 모의 주유 금액·리터 상승(`flow_lps`), 완료 보고 및 긴급 정지(E-Stop) 응답까지 모두 자동으로 보내줍니다.

```bash
cd ~/workspace/Robo_Shot/app/robot
source /opt/ros/jazzy/setup.bash
colcon build
source install/setup.bash

# 내장 더미(시뮬레이션) 로봇으로 1~11단계 자동 진행 (실제 로봇 불필요)
ros2 launch robo_shot_bridge robo_shot.launch.py motion_seconds:=0.5 flow_lps:=3.0 poll_interval:=1.0
```
- **다른 PC(로봇 PC)에서 서버에 붙을 때**:
  ```bash
  ros2 launch robo_shot_bridge robo_shot.launch.py server_url:=http://<서버IP>:8000 use_sim_robot:=true
  ```
- **실제 두산 로봇 연결 시**: `backend:=doosan` 인자 추가.

### 4-2. 풀 E2E 확인 항목
1. **로봇 연결 상태**: 대시보드(`http://localhost:5173`) 및 키오스크 상단에 로봇 연결 상태가 **정상(연결됨)** 으로 표시되는지 확인 (`GET /robot/link`가 `connected: true`).
2. **차량 진입 → 주문 → 결제 QR → 결제 완료**:
   - 대시보드 **「차량 진입 테스트」**에서 차량번호 + 더미 사진 선택 후 **진입** 클릭.
   - 주문 확정 시 관제창과 `/kiosk/1`에 **결제 QR이 동시에 표시**되는지 확인 (이 시점에는 오른쪽 `AdPanel`이 비어 있음).
   - 결제 완료 처리(`paid`) 시 `robo_shot_bridge`가 `GET /robot/task`로 작업을 받아 1~11단계를 자동 진행.
3. **주유 진행 + 맞춤 광고 + TTS**:
   - 키오스크 왼쪽 화면이 `주유구 연결(1~5)` → `주유 중(6단계, 금액·리터 실시간 상승)` → `연결 해제(7~11)` → `완료`로 자동 전환.
   - 결제 완료 직후 오른쪽 `AdPanel`에 추천 상품 **이미지 · 가격 · 멘트**가 뜨고, 약 2.5초 뒤 **TTS 음성**이 1회 재생됨.
4. **긴급 정지(E-Stop) 확인 (선택)**:
   - 주유 중 키오스크 하단 **긴급 정지** 버튼 클릭 → 로봇 정지 요청(`requested`) → 브리지 응답(`confirmed`) → 대시보드/키오스크 해제 확인.

---

## 5. 자동화 테스트 실행

### 백엔드 전체 단위·통합 테스트
```bash
cd ~/workspace/Robo_Shot/app/backend
.venv/bin/pytest -q
```
주요 광고 관련 테스트 파일:
- `tests/test_ad_recommendation.py` — 컨텍스트·임베딩·ChromaDB·API 라우터 테스트
- `tests/test_langgraph_agents.py` — LangGraph Supervisor / `AdSubgraph` / `OrderSubgraph` 테스트
- `tests/test_ad_catalog_db_sync.py` — MySQL `ad_product` 원본 시드·동기화·품절 필터·DB 장애 폴백 테스트

### 프론트엔드 단위 테스트
```bash
cd ~/workspace/Robo_Shot/app/frontend
npm test -- --run
```

### ROS 브리지 단위 테스트
```bash
cd ~/workspace/Robo_Shot/app/robot
source install/setup.bash
cd src/robo_shot_bridge && python3 -m pytest -q test
```

---

## 6. 테스트 초기화 (처음 상태로 복구)
```bash
# 차량 상태 초기화 + 날씨 Override 해제
curl -X POST http://localhost:8000/dev/reset \
  -H "Content-Type: application/json" \
  -d '{"scope":"status"}'
curl -X DELETE http://localhost:8000/ads/context/override
```
