# Robo_Shot

지능형 주유로봇 **Robo_Shot**의 Repository입니다.

컴퓨터 비전으로 차량과 번호판을 인식하고, AI 에이전트가 음성으로 주문을 받은 뒤, 두산 로봇팔이 주유를 하는 **무인 주유소** 시스템입니다.

<p>
  <img src="https://img.shields.io/badge/Doosan_Robotics-0055A4?style=flat-square&logoColor=white" alt="Doosan Robotics" />
  <img src="https://img.shields.io/badge/ROS2_Jazzy-22314E?style=flat-square&logo=ros&logoColor=white" alt="ROS2" />
  <img src="https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-20232A?style=flat-square&logo=react&logoColor=61DAFB" alt="React" />
  <img src="https://img.shields.io/badge/YOLO-111F68?style=flat-square&logo=ultralytics&logoColor=white" alt="YOLO" />
  <img src="https://img.shields.io/badge/Ubuntu-E95420?style=flat-square&logo=ubuntu&logoColor=white" alt="Ubuntu" />
</p>

## 기술 스택

| 분야 | 기술 |
|---|---|
| 로봇 | <img src="https://img.shields.io/badge/Doosan_M0609-0055A4?style=flat-square&logoColor=white" alt="Doosan" /> <img src="https://img.shields.io/badge/OnRobot_RG2-333333?style=flat-square" alt="RG2" /> <img src="https://img.shields.io/badge/ROS2_Jazzy-22314E?style=flat-square&logo=ros&logoColor=white" alt="ROS2" /> <img src="https://img.shields.io/badge/CycloneDDS-3E4E5E?style=flat-square" alt="CycloneDDS" /> |
| 컴퓨터 비전 | <img src="https://img.shields.io/badge/YOLO11s-111F68?style=flat-square&logo=ultralytics&logoColor=white" alt="YOLO" /> <img src="https://img.shields.io/badge/PP--OCRv5-0062B0?style=flat-square" alt="PaddleOCR" /> <img src="https://img.shields.io/badge/OpenCV-5C3EE8?style=flat-square&logo=opencv&logoColor=white" alt="OpenCV" /> |
| 음성 · AI | <img src="https://img.shields.io/badge/GPT--4o-412991?style=flat-square&logo=openai&logoColor=white" alt="GPT-4o" /> <img src="https://img.shields.io/badge/LangChain-1C3C3C?style=flat-square" alt="LangChain" /> <img src="https://img.shields.io/badge/Web_Speech_API-6E40C9?style=flat-square" alt="Web Speech" /> |
| 서버 · DB | <img src="https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" /> <img src="https://img.shields.io/badge/MySQL_8-4479A1?style=flat-square&logo=mysql&logoColor=white" alt="MySQL" /> <img src="https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white" alt="Docker" /> |
| 화면 | <img src="https://img.shields.io/badge/React_18-20232A?style=flat-square&logo=react&logoColor=61DAFB" alt="React" /> <img src="https://img.shields.io/badge/Vite-646CFF?style=flat-square&logo=vite&logoColor=white" alt="Vite" /> <img src="https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript" /> |

## 팀 구성 및 역할

| 역할 | 담당 | 주요 업무 |
|---|---|---|
| **Vision Engineer** | 희범 | 관제 카메라 차량·번호판 인식, 정차 판정 |
| **Backend & Communication Engineer** | 병옥, 세웅 | 웹서버·DB, 대기열·결제, 모듈 간 통신(HTTP·ROS2), 키오스크·대시보드 화면 |
| **AI Agent Engineer** | 연수 | 음성 주문 의도 분석, 복창·"네/아니오" 확인 대화 |
| **Robot Motion Engineer** | 규진 | 두산 로봇팔 주유 동작 11단계 구현·보정 |

---

## 전체 구성

```
 [관제 카메라 C270]
        │ YOLO(차 → 번호판) + PP-OCRv5 + cm 정차 판정
        ▼
 [Vision]  ── HTTP ──▶  [Backend: FastAPI + MySQL]  ◀── HTTP ──  [Kiosk / Dashboard: React]
  app/vision   PUT /car      app/backend                 GET /car     app/frontend
               /leave          │   ▲                     /voice/*     (라인마다 터치스크린 1대)
                               │   │  /voice → 주문 대화 에이전트(gpt-4o)  backend domain/voice
                     GET /robot/task (polling)
                               ▼   │ PUT /robot/actions, /complete
                       [server_bridge]  (ROS2 노드)
                               │ ROS2 Action: Fueling
                               ▼
                       [fueling_action_server]  ── 동작 액션 11개 ──▶ [fuel_motion_server] ──▶ 두산 M0609
                         app/robot (ROS2 Jazzy)                                                + RG2 그리퍼
```

| 폴더 | 내용 | 실행 |
|---|---|---|
| `app/backend` | FastAPI (Layered + DDD), MySQL(docker) | `uvicorn src.main:app` |
| `app/frontend` | React 18 + Vite + TS (Atomic Design, Zustand) | `npm run dev` |
| `app/vision` | 관제 비전 (YOLO11s 2단계 + PP-OCRv5 + cm 판정) → 상세는 [app/vision/README.md](app/vision/README.md) | `python -m robo_shot_vision` |
| `app/robot` | ROS2 워크스페이스: 인터페이스 13개, 브리지·순서·동작 노드 | `ros2 launch robo_shot_bridge robo_shot.launch.py` |

---

## 고객 흐름 (구현 기준)

```
 ① 진입     비전이 라인 정지 구역에 2초 이상 멈춘 차를 확정 → PUT /car (is_line=true)
            서버: 로봇이 비어 있으면 ready, 다른 라인 차가 주유 중이면 waiting (방문기록 1건)
 ② 주문     키오스크 주문 화면 · AI 에이전트가 안내 → 손님 발화 → 복창 → "네"
            (재방문이면 저장된 유종으로 유종 질문 생략, 복창에는 항상 유종 포함)
            화면 터치로도 유종·금액(3/5/7만 원, 직접 입력) 선택 가능
 ③ 결제     "네" 확정 시점에만 유종 저장 → 결제 QR → 휴대폰 결제 → PUT /car/{번호}/pay → paid
 ④ 주유     server_bridge 가 polling 으로 paid 차량 발견 → Fueling 액션 → 로봇 11단계
            키오스크: 단계 진행, 모의 주유 금액·리터가 계량기처럼 올라감
 ⑤ 완료     로봇 성공 → PUT /car/{번호}/complete → done, 대기 차량이 ready 로
            키오스크: 노즐 반납·주유구 닫힘·대기 자세가 모두 보고됐을 때만 "출발하셔도 됩니다"
 ⑥ 이탈     비전이 번호판·차 박스를 15초 못 보면 PUT /car/{번호}/leave
            ready/waiting 이면 대기열에서 빠지고(left) 다음 차량이 ready, 주유 중(paid)이면 무시
```

### 차량 상태 (`car.status`)

```
(없음/done/left) ──라인 정상 진입──▶ ready   (로봇이 비어 있을 때)
                                └──▶ waiting (다른 라인 차량이 ready/paid)
ready ──결제──▶ paid ──주유 완료──▶ done
waiting ──앞 차량 완료·이탈──▶ ready (먼저 기다린 차량부터)
ready/waiting ──이탈──▶ left
```
- 로봇은 1대, 라인은 2개라 **ready·paid 차량은 항상 최대 1대**입니다 (대기열 판단은 잠금으로 직렬화, uvicorn 워커 1개 기준).
- 주유를 마친 차가 빠져나가며 다시 감지돼도 120초 동안은 대기열에 다시 넣지 않습니다.

### 데이터베이스 (MySQL 8, `robo_shot`)

| 테이블 | 용도 | 주요 칼럼 |
|---|---|---|
| `car` | 차량 1대당 1행 | car_num, is_line, line_num, fuel_type, status, updated_at, status_updated_at |
| `payment` | 방문기록 (대기열에 들어갈 때 1건) | car_num, paid_at, amount(결제 시) |
| `robot_action` | 로봇 주유 1건의 실행 기록 | car_num, status, step, step_index/step_count, dispensed_amount, dispensed_liters, message, 시각들 |
| `robot_stop` | 화면 긴급 정지 (해제 전 최대 1건) | line_num, car_num, status(requested·confirmed·failed·released), message, 시각들 |
| `alert` | 관리자 호출 (라인마다 진행 중 1건) | kind(help·emergency·fault), line_num, car_num, message, status(open·acknowledged·resolved), 시각들 |

- 테이블은 서버 시작 시 자동 생성되고, 나중에 추가된 열은 시작할 때 자동으로 추가합니다 (`infrastructure/db/migrations.py`, Alembic 도입 전 임시).

---

## 모듈 간 통신

### HTTP API (Backend)

| 메서드 · 경로 | 누가 | 용도 |
|---|---|---|
| `PUT /car` | 비전 | 진입·상태 변경 등록 (`car_num`, `is_line`, `line_num`) |
| `PUT /car/{car_num}/leave` | 비전·대시보드 | 이탈 (대기열에서 빼기) |
| `GET /car` | 키오스크·대시보드 | 차량 목록·상태 (polling) |
| `PUT /car/{car_num}/fuel-type` | 키오스크 | 터치 주문 시 유종 저장 |
| `PUT /car/{car_num}/pay` | 결제 페이지 | 결제 완료 → paid |
| `PUT /car/{car_num}/complete` | server_bridge·대시보드 | 주유 완료 → done, 다음 차량 ready |
| `GET /robot/task` | server_bridge | 주유할 차량 polling (`start`, 차량·금액·모의 단가) |
| `POST·PUT·GET /robot/actions` | server_bridge·키오스크 | 로봇 실행 기록 (단계·모의 주유량) |
| `GET /voice/status` | 키오스크 | AI 음성 주문 사용 가능 여부와 듣기·읽기 방식 |
| `POST /voice/session/start·turn·reset` | 키오스크 | AI 에이전트 대화 (첫 안내 / 발화 1번 / 다시 시작) |
| `POST /voice/tts` | 키오스크 | 안내 문구 서버 음성 (tts=openai 일 때) |
| `POST /alerts` | 키오스크 | 관리자 호출 (`help` 도움 요청 · `emergency` 긴급 정지 화면). 같은 라인에 진행 중이면 그 알림을 갱신·격상 |
| `GET /alerts` | 대시보드·키오스크 | 알림 목록 (`active=true` 처리 안 된 것, `line_num` 라인별) |
| `PUT /alerts/{id}/ack · /resolve` | 대시보드 | 관리자 확인 · 처리 완료 |
| `POST /robot/stop` | 키오스크 | 화면 긴급 정지 요청 (관리자 긴급 호출도 함께). 로봇은 `GET /robot/task`의 `stop=true`로 받음 |
| `PUT /robot/stop/{id}/ack` | server_bridge | `/robo_shot/robot/stop` 응답 보고 → `confirmed`(멈춤 확인) · `failed` |
| `GET /robot/stop` · `POST /robot/stop/release` | 키오스크·대시보드 | 정지 상태 조회 · 관리자 해제 (→ 브리지가 `/robo_shot/robot/reset`) |
| `GET /fuel-prices` | 키오스크 | 실시간 유가 (한국석유공사 전국 평균, 1시간마다 갱신) |
| `POST /dev/reset` | 대시보드(개발) | 테스트 데이터 초기화 (`ENABLE_DEV_TOOLS=false`면 막힘) |

API 문서: 서버 실행 후 `http://<서버>:8000/docs`

### ROS2 (robo_shot_interfaces, 13개)

| 인터페이스 | 이름 | 용도 |
|---|---|---|
| `Fueling.action` | `/fueling` | 서버 쪽 브리지 → 로봇: 주유 1건 (단계 피드백, 모의 주유량, 출차 플래그) |
| `CoverOpen` … `GoHome` (11개 action) | `/robo_shot/arm/*`, `/robo_shot/dispense` | 단계별 로봇 동작 (아래 표) |
| `RobotState.msg` | `/robo_shot/robot/state` | 로봇 모드·단계·그리퍼 상태 방송 |
| `std_srvs/Trigger` | `/robo_shot/robot/stop`, `/robo_shot/robot/reset` | 정지(응답이 와야 "멈춤 확인") / 관리자 정리 후 해제 |

**주유 11단계** (`app/robot/src/robo_shot_interfaces/action/`)

| 단계 | 액션 | 동작 (DoosanMotion) | 키오스크 |
|---|---|---|---|
| 1 | CoverOpen | 주유구 커버 열기 `cover_open` | 주유구 연결 |
| 2 | CapOpen | 캡 돌려 빼기 `cap_open` | 주유구 연결 |
| 3 | CapStore | 캡 보관 `cap_store` | 주유구 연결 |
| 4 | PumpPick | 노즐 집기 `pump_pick` | 주유구 연결 |
| 5 | PumpFuel | 노즐 넣기 `pump_fuel` | 주유구 연결 |
| 6 | Dispense | **모의 주유**: 결제 금액까지 금액·리터를 올리며 보고 | 주유 중 |
| 7 | PumpPlace | 노즐 빼서 반납 `pump_place` | 연결 해제 |
| 8 | CapPick | 캡 집기 `cap_pick` | 연결 해제 |
| 9 | CapClose | 캡 닫기 `cap_close` | 연결 해제 |
| 10 | CoverClose | 커버 닫기 `cover_close` | 연결 해제 |
| 11 | GoHome | 대기 자세 | 완료 |

- `fuel_motion_server`는 **순서 검사**를 합니다 (노즐을 든 채 캡을 집는 등 순서가 틀리면 움직이지 않고 `WRONG_ORDER`).
- 실패하면 그 자리에서 멈추고 `failed_step`·`error_code`를 보고합니다. 노즐·캡을 든 채 자동으로 되돌리지 않으며(관리자 확인), 서버는 그 차량을 자동으로 다시 시작하지 않습니다.
- 모의 주유 리터 = 결제 금액 ÷ 모의 단가 (휘발유 1,700 · 경유 1,600 원/L, `.env`로 변경). **실제 계량값이 아니며** 화면에도 "모의 주유 값"으로 표시합니다.

### 네트워크

- 로봇 망: 두산 컨트롤러 `192.168.1.100`, 서버 PC 유선 `192.168.1.20`(고정). 로봇 PC의 `server_bridge`는 `server_url:=http://192.168.1.20:8000`으로 polling 합니다.
- 비전 PC는 **서버와 같은 망**이어야 합니다. 건물 와이파이(172.16.0.x)는 기기끼리 통신을 막으므로 같은 스위치(유선)·같은 핫스팟으로 연결합니다.
- 여러 PC가 ROS2로 통신할 때: `source app/robot/config/robo_shot_env.sh` (CycloneDDS, `ROS_DOMAIN_ID=42`, 상대 IP 지정. `.bashrc`의 `lo` 전용 설정을 그 터미널에서만 덮어씀).

---

## 화면

| 주소 | 화면 |
|---|---|
| `/` | 대시보드: 1·2번 라인 고객 화면 미리보기 + 차량 표(주유 완료·대기열에서 빼기) + 차량 진입 테스트 + 음성 주문 패널 |
| `/kiosk/1`, `/kiosk/2` | 고객용 터치스크린 (1920×1080, 창 크기에 맞춰 확대·축소) |
| `/pay?car=…` | 휴대폰 결제 페이지 (QR로 열림, 테스트용 결제) |
| `/kiosk-preview/<단계>` | 개발용: 서버 없이 단계별 화면 (`order`, `payment`, `fueling`, `done`, `waiting`, `fault`, `emergency` …) |

- 키오스크는 **서버·로봇 보고로만** 화면을 바꿉니다. 근거 없는 "확인됨"·예상 대기 시간은 표시하지 않습니다.
- 디자인: 짙은 그래파이트 상단 바, 밝은 회색 바탕, 흰 작업 영역, 에메랄드 초록(버튼·완료)·앰버(현재 단계·주유 진행). 빨강은 긴급 정지만.
- 도움 요청·긴급 정지 버튼은 모든 정상 화면 같은 자리. 화면의 긴급 정지는 **로봇에 정지를 요청**하는 기능이며 현장 비상 정지 장치를 대신하지 않습니다.

## AI 음성 주문

```
손님 말 → (듣기) → 글자 → 서버 /voice → 주문 대화 에이전트(gpt-4o): 의도 분석·복창·네/아니오
       → 답 글자 → (읽기) → "네" 확정 시 유종 저장 + 결제 QR
```

| 설정 (`app/backend/.env`) | 기본값 | 설명 |
|---|---|---|
| `OPENAI_API_KEY` | — | 없으면 키오스크는 기존 방식(크롬 인식 + 규칙 해석)으로 동작 |
| `VOICE_STT_PROVIDER` | `browser` | 듣기: `browser`(크롬 음성 인식) \| `openai`(녹음 → OpenAI STT) |
| `VOICE_TTS_PROVIDER` | `browser` | 읽기: `browser`(브라우저 음성) \| `openai`(OpenAI TTS) |
| `AGENT_MODEL` | `gpt-4o` | 에이전트 모델 |
| `KNOC_API_KEY` | — | [공공데이터포털 한국석유공사_전국 주유소 평균가격 오픈 API](https://www.data.go.kr/data/15150932/openapi.do) 활용신청으로 받은 인증키 (실제 호출은 한국석유공사 서버). 있으면 모의 주유 단가를 전국 평균 판매가(휘발유 B027, 경유 D047)로 `FUEL_PRICE_REFRESH_HOURS`(기본 1)시간마다 갱신. 없거나 실패하면 마지막 값, 처음이면 기본 단가(1700/1600) |

모의 주유 단가는 로봇(`GET /robot/task`의 `unit_price`), 음성 주문의 리터 → 금액 환산, 키오스크 하단 '실시간 유가' 가격판과 주유량 안내에 같이 쓰입니다. 지금 값은 `GET /fuel-prices`로 확인합니다.

- 듣기: 말이 멈춘 뒤 **3초** 조용하면 끝, 처음 말을 시작하기까지 **8초** 기다림. 대답이 없으면 **3초 쉬고** 에이전트가 다시 묻습니다 (최대 2번).
- 대화 상태는 서버 메모리에 차량별로 둡니다 (서버 재시작 시 처음부터).

---

## 개발 환경 구축

`.venv`, `node_modules`, ROS2 빌드 결과물(`build/ install/ log/`), `__pycache__`는 git에 올리지 않습니다. clone 후 각자 아래 스크립트로 만듭니다.

```bash
./setup.sh            # DB(MySQL docker) + 백엔드 .venv + 프론트 npm + 로봇 colcon
./setup.sh vision     # 비전(YOLO) — PyTorch 포함이라 필요한 사람만. OCR 환경은 app/vision/README.md 참고
./test.sh             # 전체 테스트 (backend / frontend / vision / robot)
```

- 필요한 것: Python 3.12 + `python3-venv`, Node.js 18 이상, Docker, (로봇) ROS2 Jazzy + `ros-jazzy-rmw-cyclonedds-cpp`
- 패키지를 추가하면 `requirements.txt`(백엔드·비전)나 `package.json`(프론트)에 적고 커밋합니다.

## 실행 (한 PC에서 전체 시험)

```bash
# 1) DB
cd app/backend && docker compose up -d
# 2) 백엔드 (다른 PC에서 접속하려면 0.0.0.0)
env -u PYTHONPATH .venv/bin/uvicorn src.main:app --host 0.0.0.0 --port 8000 --reload
# 3) 화면
cd app/frontend && npm run dev            # 다른 기기에서 보려면 npm run dev -- --host
# 4) 브리지 + 시뮬레이션 로봇 (로봇 없이 11단계 진행)
cd app/robot && source /opt/ros/jazzy/setup.bash && colcon build && source install/setup.bash
ros2 launch robo_shot_bridge robo_shot.launch.py motion_seconds:=0.5 flow_lps:=3.0 poll_interval:=1.0
# 5) 비전 (선택)
cd app/vision && env -u PYTHONPATH .venv/bin/python -m robo_shot_vision --config config.json --show
```

- 실제 로봇: `backend:=doosan` (로봇 담당이 `motion_backends.py`의 `make_doosan_backend()`에 DoosanMotion 연결 필요), 로봇 PC에서는 `server_url:=http://192.168.1.20:8000 use_sim_robot:=true`.
- 테스트 데이터 정리: `curl -X POST "localhost:8000/dev/reset?scope=status"` (상태만) / `scope=all` (모두 삭제)

## 테스트

| 모듈 | 명령 | 개수 |
|---|---|---|
| 백엔드 | `cd app/backend && env -u PYTHONPATH PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/pytest -q -p asyncio` | 49 |
| 프론트 | `cd app/frontend && npx vitest run` | 109 |
| ROS 브리지 | `cd app/robot && source install/setup.bash && cd src/robo_shot_bridge && python3 -m pytest -q test` | 19 |
| 비전 · 에이전트 | 각 폴더 README 참고 | — |

---

## 안전 · 개인정보

- **확정 전에는 저장하지 않습니다.** 유종은 고객이 "네"라고 답한 시점에만 저장하고, 재방문 차량도 복창에 유종을 포함해 번호판 오인식·혼유를 바로잡을 수 있게 합니다.
- **근거 없는 상태를 표시하지 않습니다.** 로봇 보고가 없으면 "확인 안 됨", 출발 안내는 로봇의 노즐 반납·주유구 닫힘·대기 자세 보고가 모두 있을 때만 합니다. 그리퍼 잡힘·삽입은 센서가 없어 **동작 명령 완료 기준**입니다.
- **번호판은 개인정보입니다.** 접근 권한과 보관 기간은 팀에서 정합니다.
- 서버 API에는 아직 **인증이 없습니다.** 테스트용 망에서만 운영하세요.

## 남은 일

- [ ] 실제 로봇 연결: `make_doosan_backend()`, 동작 9개 보정 좌표, 대기 자세(`home_joints`)
- [ ] 동작별 시간 제한(TIMEOUT), 키오스크 긴급 정지 → 로봇 정지 서비스 연결
- [ ] 비전 전송 실패 시 재시도, 서버 API 인증
- [ ] 도움 요청·관리자 호출 연결, 실제 결제 연동
- [ ] 번호판 인식 신뢰도 기준값 확정, 번호판 데이터 접근 권한·보관 기간
- [ ] Alembic 마이그레이션 도입
