# Robo-Shot 시스템 파이프라인

무인 주유 로봇 Robo-Shot의 장치 구성, 통신, 차량 1대의 처리 흐름, 이상 상황 처리를 정리한 문서입니다.
기준: `feat/call` 브랜치 (2026-12-01, 관리자 호출·긴급 정지 연결 포함).

---

## 1. 전체 구조

```
 [관제 카메라]                                                    [휴대폰]
      │                                                             │ QR 결제
      ▼                                                             ▼
 ① 비전 PC ──HTTP PUT /car, /leave──▶ ② 서버 PC  FastAPI :8000  ◀──HTTP polling── ③ 키오스크 (라인별) · 대시보드
                                        ├ MySQL (127.0.0.1:3306, 서버 안에서만)
                                        ├ 주문 대화 에이전트 (gpt-4o)
                                        ├ 실시간 유가 (한국석유공사, 1시간마다)
                                        ├ 관리자 호출 (alert)
                                        └ 긴급 정지 (robot_stop)
                                        ▲
                      HTTP polling 0.5초 │ GET /robot/task (start · stop)
                                        │ PUT /robot/actions · /robot/stop/{id}/ack · /car/{번호}/complete
                              ⑤ 로봇 PC (ROS2 Jazzy)
                                 server_bridge ─Fueling 액션─▶ 순서 노드 ─동작 11개─▶ 동작 노드 ─▶ 두산 M0609 + RG2
                                      └──── /robo_shot/robot/stop · /reset (Trigger) ────────────▶ 동작 노드
```

**원칙**

- 데이터는 서버 PC에만 있다. 비전·로봇 PC에는 저장하지 않는다.
- 비전·로봇·화면은 서버에 보고하거나 서버를 polling한다. 서버는 누구에게도 먼저 연결하지 않는다.
- ROS2는 로봇 PC 안에서만 쓴다. PC 사이는 모두 HTTP.

| 장치 | 폴더 | 실행 |
|---|---|---|
| 서버 (백엔드) | `app/backend` | `uvicorn src.main:app --host 0.0.0.0 --port 8000` (alias `rs-server`) |
| 키오스크·대시보드 | `app/frontend` | `npm run dev` → `/kiosk/1`, `/kiosk/2`, `/` |
| 비전 | `app/vision` | `python -m robo_shot_vision` (`server_url: http://<서버 IP>:8000`) |
| 로봇 | `app/robot` | `ros2 launch robo_shot_bridge robo_shot.launch.py server_url:=http://<서버 IP>:8000` |

---

## 2. 정상 흐름 (차 1대)

| 단계 | 누가 | 하는 일 | 통신 |
|---|---|---|---|
| ① 진입 | 비전 | 차 → 번호판 YOLO, PP-OCR, 테이프 기준 cm 정차 판정, 2초 확정 | `PUT /car` |
| ② 대기열 | 서버 | 로봇이 비면 `ready`, 다른 차가 `ready`·`paid`면 `waiting`. 방문 기록 1건 | — |
| ③ 주문 | 키오스크 + 에이전트 | 크롬 STT → 서버 에이전트가 이해·복창 → "네"일 때만 유종 저장 → 결제 QR. 리터 주문은 실시간 유가로 금액 환산. 터치 주문도 가능 | `GET /car` 1.5초, `/voice/*` |
| ④ 결제 | 휴대폰 | 결제 → 차량 `paid` | `PUT /car/{번호}/pay` |
| ⑤ 로봇 호출 | server_bridge | 0.5초마다 작업 확인 → 금액·실시간 단가를 받아 Fueling 전송, 실행 기록 생성 | `GET /robot/task`, `POST /robot/actions` |
| ⑥ 주유 11단계 | 순서 노드 + 동작 노드 | 아래 11단계를 차례로 실행 | 0.3초마다 `PUT /robot/actions` |
| ⑦ 표시 | 키오스크 | 0.5초마다 진행 확인. 1–5 연결 중 / 6 주유 중 / 7–11 마무리. 금액·리터가 끊김 없이 올라감 | `GET /robot/actions` |
| ⑧ 완료 | server_bridge | 차량 `done`, 대기 차량이 `ready`로 | `PUT /car/{번호}/complete` |
| ⑨ 이탈 | 비전 | 번호판·차 박스가 15초 동안 안 보이면 대기열에서 뺌 (주유 중이면 무시). `done` 차량은 120초 동안 재진입 막음 | `PUT /car/{번호}/leave` |

**주유 11단계**

1. 커버 열기
2. 캡 열기
3. 캡 보관
4. 노즐 집기
5. 노즐 넣기
6. 모의 주유 (리터 = 결제 금액 ÷ 단가, 결제 금액에 닿으면 정확히 멈춤)
7. 노즐 반납
8. 캡 집기
9. 캡 닫기
10. 커버 닫기
11. 대기 자세

키오스크의 "출발하셔도 됩니다"는 노즐 반납·주유구 닫힘·대기 자세 보고가 모두 있을 때만 표시한다.

---

## 3. 이상 상황 흐름

### 3.1 관리자 호출

```
키오스크 [도움 요청] / [관리자 호출]      ─┐
로봇 주유 실패 (robot_action → failed)     ─┼─▶ 서버 alert (라인마다 진행 중 1건, 더 급한 종류로 격상)
긴급 정지 요청                              ─┘
   대시보드: 2초마다 확인 → 맨 위 알림판 + 알림음 → [확인] → [해결]
   키오스크: 2초마다 확인 → "관리자에게 알렸습니다" → "관리자가 확인했습니다. 곧 도착합니다" (음성 포함)
```

| 종류 | 만드는 쪽 | 급한 정도 |
|---|---|---|
| `help` | 키오스크 [도움 요청] | 낮음 |
| `fault` | 서버 (로봇 실행 기록이 `failed`가 될 때, 같은 트랜잭션) | 중간 |
| `emergency` | 키오스크 긴급 정지 화면 [관리자 호출], 긴급 정지 요청 | 높음 |

### 3.2 긴급 정지

```
키오스크 [긴급 정지] → POST /robot/stop (requested) + emergency 알림
   → 브리지: 다음 polling(0.5초 안)에 stop=true → /robo_shot/robot/stop 호출 → PUT /robot/stop/{id}/ack
   → confirmed: 키오스크 "로봇이 멈췄습니다"
     failed   : 키오스크 "현장의 비상 정지 버튼을 누르세요"
   → 정지 중엔 새 주유 없음. 주유 중이던 차량은 STOPPED로 실패 기록 (자동 재시작 안 함)
대시보드 [정지 해제] → "현장 확인했나요?" → POST /robot/stop/release → 브리지가 /robo_shot/robot/reset
```

- 시뮬레이션 시험: 정지 요청 → 로봇 `confirmed`까지 0.45초, 해제 → reset 정상.
- 로봇이 1대이므로, 다른 라인에서 눌렀어도 이 라인 차량이 주유 중(`paid`)이면 이 키오스크도 긴급 정지 화면이 된다.
- 화면 정지는 서버·네트워크가 살아 있어야 전달된다. 현장 비상 정지 장치를 대신하지 않는다.

---

## 4. 통신 정리

| 구간 | 방식 | 주기 |
|---|---|---|
| 비전 → 서버 | HTTP 보고 | 판정이 확정되거나 바뀔 때 |
| 키오스크 → 서버 | HTTP polling | 차량 1.5초, 로봇 기록 0.5초, 긴급 정지 1초, 알림 2초, 유가 1분 |
| 대시보드 → 서버 | HTTP polling | 차량 3초, 알림·정지 2초 |
| 로봇 → 서버 | HTTP polling·보고 | 작업·정지 0.5초 (주유 중에도), 진행 보고 0.3초 |
| 로봇 PC 내부 | ROS2 액션·서비스 | Fueling 1개, 동작 액션 11개, 정지·해제 서비스 (CycloneDDS, `ROS_DOMAIN_ID=42`) |
| 서버 → 한국석유공사 | HTTP | 1시간마다 (`avgAllPrice.do`, 실패 시 10분 뒤 재시도) |
| 서버 → OpenAI | HTTP | 음성 주문 발화마다 |

### HTTP API

| 메서드 · 경로 | 누가 | 용도 |
|---|---|---|
| `PUT /car` | 비전 | 진입·상태 변경 |
| `PUT /car/{번호}/leave` | 비전·대시보드 | 이탈 |
| `GET /car` | 키오스크·대시보드 | 차량 목록·상태 |
| `PUT /car/{번호}/fuel-type` | 키오스크 | 터치 주문 유종 저장 |
| `PUT /car/{번호}/pay` | 결제 페이지 | 결제 완료 → `paid` |
| `PUT /car/{번호}/complete` | server_bridge | 주유 완료 → `done` |
| `GET /robot/task` | server_bridge | 주유할 차량 (`start`, 금액, 단가) · 긴급 정지 (`stop`, `stop_id`) |
| `POST·PUT·GET /robot/actions` | server_bridge·키오스크 | 로봇 실행 기록 (단계, 모의 주유량) |
| `POST /robot/stop` | 키오스크 | 긴급 정지 요청 |
| `PUT /robot/stop/{id}/ack` | server_bridge | 로봇 정지 응답 보고 |
| `GET /robot/stop` · `POST /robot/stop/release` | 키오스크·대시보드 | 정지 상태 · 관리자 해제 |
| `POST /alerts` · `GET /alerts` | 키오스크·대시보드 | 관리자 호출 · 목록 |
| `PUT /alerts/{id}/ack` · `/resolve` | 대시보드 | 확인 · 처리 완료 |
| `GET /fuel-prices` | 키오스크 | 실시간 유가 |
| `GET /voice/status` · `POST /voice/session/*` | 키오스크 | AI 음성 주문 |
| `POST /dev/reset` | 대시보드 (개발) | 테스트 데이터 초기화 |

---

## 5. 서버 데이터 (MySQL `robo_shot`)

| 테이블 | 내용 |
|---|---|
| `car` | 차량 1대 1행, 상태 (`ready` / `waiting` / `paid` / `done` / `left`) |
| `payment` | 방문 기록·결제 금액 |
| `robot_action` | 주유 1건의 단계, 모의 주유량, 결과 |
| `alert` | 관리자 호출 (`help` / `emergency` / `fault`, `open` → `acknowledged` → `resolved`) |
| `robot_stop` | 화면 긴급 정지 (`requested` / `confirmed` / `failed` / `released`) |

- DB 포트는 `127.0.0.1`로만 열려 있다. 다른 PC는 DB에 직접 붙을 수 없고 API로만 접근한다.
- 테이블은 서버 시작 시 자동 생성된다.

---

## 6. 안전장치

| 위치 | 장치 |
|---|---|
| 비전 | 2초 확정으로 오인식 거름, 번호판이 가려져도 차 박스로 추적, 이탈 15초 |
| 서버 | `ready`·`paid`는 항상 1대, 결제 전에는 로봇 시작 안 함, 정지 중에는 새 주유 없음 |
| 에이전트 | 유종을 넣어 복창, 고객이 "네"일 때만 확정 |
| 브리지 | 같은 차량은 한 번만 시작, 실패 차량은 자동 재시작 안 함, 주유 중에도 정지 확인 |
| 로봇 | 동작 순서 검사(`WRONG_ORDER`), 실패하면 그 자리에서 멈춤, 정지 후에는 reset 전까지 아무 동작도 안 함 |
| 화면 | "멈췄습니다", "확인했습니다"는 서버·로봇 응답이 있을 때만 표시 |

---

## 7. 설정 (`app/backend/.env`)

| 키 | 용도 |
|---|---|
| `DB_*`, `MYSQL_ROOT_PASSWORD` | MySQL 접속 |
| `OPENAI_API_KEY` | 주문 대화 에이전트 (gpt-4o) |
| `OIL_INFO_API_KEY` | 한국석유공사 전국 주유소 평균가격 API 인증키 |
| `FUEL_PRICE_REFRESH_HOURS` | 유가 갱신 간격 (기본 1) |
| `VOICE_STT_PROVIDER`, `VOICE_TTS_PROVIDER` | 듣기·읽기 방식 (기본 `browser`) |

`.env`는 git에 올리지 않는다. 새 PC에서는 `cp .env.example .env` 후 값을 채운다.

