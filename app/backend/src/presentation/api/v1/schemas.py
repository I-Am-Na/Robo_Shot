from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.domain.ad.value_objects import (
    AdItem,
    AdRecommendation,
    ContextOverride,
    EnvironmentContext,
    MatchedAd,
)
from src.domain.car.value_objects import FuelType


class CarVisitRequest(BaseModel):
    car_num: str = Field(..., min_length=1, max_length=20, examples=["12가3456"])
    is_line: bool
    line_num: Literal[1, 2]
    fuel_type: FuelType | None = Field(
        default=None, description="휘발유 또는 경유. 생략하면 저장된 값을 유지한다."
    )
    snapshot_b64: str | None = Field(
        default=None,
        max_length=10_000_000,
        description="선택: 관제 캠 스냅샷(base64). 전달 시 정차 확정 후 백그라운드 맞춤 광고 분석을 비차단으로 트리거한다.",
    )
    car_bbox: tuple[int, int, int, int] | None = Field(
        default=None,
        description="선택: 전체 관제 프레임 내 대상 차량의 픽셀 바운딩 박스 [x1, y1, x2, y2]. 전달 시 해당 차량만 크롭해 분석한다.",
    )


class CarVisitResponse(BaseModel):
    success: bool
    message: str
    status: str | None = Field(None, description="처리 후 차량 상태(ready | waiting | done | null)")


class LeaveCarResponse(BaseModel):
    success: bool
    message: str = Field(..., description="left(대기열에서 빠짐) | ignored(주유 중이라 무시)")
    status: str | None = None
    next_car_num: str | None = Field(None, description="이어서 ready가 된 차량. 없으면 null")


class CompleteFuelingResponse(BaseModel):
    success: bool
    message: str
    next_car_num: str | None = Field(None, description="이어서 ready가 된 차량. 대기 차량이 없으면 null")


class CarItem(BaseModel):
    car_num: str
    is_line: bool
    line_num: int
    fuel_type: str | None = Field(None, description="휘발유 | 경유 | null")
    status: str | None = Field(None, description="ready(주유 준비) | waiting(대기) | done(완료) | null")
    updated_at: datetime = Field(..., description="마지막 감지 일시")
    status_updated_at: datetime | None = Field(None, description="상태 변경 일시")


class CarListResponse(BaseModel):
    success: bool
    message: str
    cars: list[CarItem] = []


class FuelTypeOrderRequest(BaseModel):
    fuel_type: FuelType = Field(..., description="휘발유 | 경유")


class BaseResponse(BaseModel):
    success: bool
    message: str


class PayRequest(BaseModel):
    fuel_type: FuelType = Field(..., description="휘발유 | 경유")
    amount: int = Field(..., gt=0, le=10_000_000, description="결제 금액(원)")
    expires_at: int | None = Field(
        None, gt=0, description="결제 QR 제한시간 (epoch ms, 키오스크가 정함). 지나면 410. 없으면 검사하지 않음"
    )


class RobotLinkResponse(BaseModel):
    success: bool
    message: str = Field(..., description="connected | lost(끊김) | never(서버가 켜진 뒤 한 번도 안 옴)")
    connected: bool
    last_seen_at: datetime | None = Field(None, description="로봇이 마지막으로 GET /robot/task 를 부른 시각")
    seconds_since: float | None = Field(None, description="그로부터 지난 초")
    timeout_seconds: float


class RobotTaskResponse(BaseModel):
    success: bool
    message: str
    start: bool = Field(..., description="true면 아래 차량 주유를 시작한다")
    car_num: str | None = None
    line_num: int | None = Field(None, description="주유 라인(1 또는 2)")
    fuel_type: str | None = Field(None, description="휘발유 | 경유")
    amount: int | None = Field(None, description="결제 금액(원)")
    unit_price: float | None = Field(None, description="모의 주유 단가(원/L). 한국석유공사 전국 평균 판매가 (없으면 기본값)")
    stop: bool = Field(False, description="true면 화면 긴급 정지 중: /robo_shot/robot/stop 호출 후 PUT /robot/stop/{stop_id}/ack")
    reset_id: int | None = None
    stop_id: int | None = Field(None, description="정지 요청 id (stop=true 일 때)")


class FuelPriceResponse(BaseModel):
    success: bool
    message: str = Field("", description="마지막 갱신 실패 이유 (지금 값은 그대로 씀)")
    gasoline: float = Field(..., description="휘발유 단가(원/L)")
    diesel: float = Field(..., description="경유 단가(원/L)")
    source: str = Field(..., description="knoc(한국석유공사 전국 평균 판매가) | default(설정 기본값)")
    trade_date: date | None = Field(None, description="가격 기준일")
    fetched_at: datetime | None = Field(None, description="마지막으로 받은 시각")


class RobotActionCreateRequest(BaseModel):
    car_num: str = Field(..., min_length=1, max_length=20)
    line_num: Literal[1, 2]
    fuel_type: FuelType
    amount: int = Field(..., gt=0)


class RobotActionUpdateRequest(BaseModel):
    status: Literal["running", "succeeded", "failed", "canceled", "rejected"]
    step: str | None = Field(None, max_length=50, description="지금 단계 (feedback)")
    step_index: int | None = Field(None, ge=1)
    step_count: int | None = Field(None, ge=1)
    message: str | None = Field(None, max_length=255, description="결과 메시지·실패 이유")
    dispensed_amount: int | None = Field(None, ge=0, description="모의 주유 금액(원), 6단계에서 증가")
    dispensed_liters: float | None = Field(None, ge=0, description="모의 주유량(L)")


class RobotActionItem(BaseModel):
    id: int
    car_num: str
    line_num: int
    fuel_type: str
    amount: int
    status: str = Field(..., description="requested | running | succeeded | failed | canceled | rejected")
    step: str | None
    step_index: int | None
    step_count: int | None
    message: str | None
    dispensed_amount: int | None = None
    dispensed_liters: float | None = None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RobotActionResponse(BaseModel):
    success: bool
    message: str
    action: RobotActionItem | None = None


class TodayStatsResponse(BaseModel):
    success: bool
    message: str = ""
    count: int = Field(..., description="오늘 끝난 주유 (성공 + 실패)")
    succeeded: int
    failed: int
    amount: int = Field(..., description="실제 주유 금액 합(원)")
    liters: float
    fail_rate: float = Field(..., description="실패율(%)")


class RobotActionListResponse(BaseModel):
    success: bool
    message: str
    actions: list[RobotActionItem] = []


# --- 로봇 실행 단계별 이력 (robot_action_log) ---

class RobotActionLogCreateRequest(BaseModel):
    step_index: int = Field(..., ge=1, le=10)
    status: Literal["succeeded", "failed"]
    message: str | None = Field(None, max_length=255)


class RobotActionLogItem(BaseModel):
    id: int
    robot_action_id: int
    step_index: int
    step_seq: int
    step_name: str
    status: str
    message: str | None
    completed_at: datetime


class RobotActionLogResponse(BaseModel):
    success: bool
    message: str
    log: RobotActionLogItem | None = None  # None = 기록 대상 아님(DISPENSE/HOME 등), 정상 케이스


class RobotActionLogListResponse(BaseModel):
    success: bool
    message: str
    action: RobotActionItem | None = None
    logs: list[RobotActionLogItem] = []


# ---- AI 음성 주문 ----

class VoiceStatusResponse(BaseModel):
    success: bool
    message: str
    enabled: bool = Field(..., description="true면 키오스크가 AI 에이전트로 주문을 받는다")
    stt: str = Field("browser", description="듣기: browser(브라우저가 인식해 글자를 보냄) | openai(녹음을 서버로)")
    tts: str = Field("browser", description="읽기: browser(브라우저 내장 음성) | openai(서버 mp3)")


class VoiceStartRequest(BaseModel):
    car_num: str = Field(..., min_length=1, max_length=20)


class VoiceTurnRequest(BaseModel):
    car_num: str = Field(..., min_length=1, max_length=20)
    audio_b64: str | None = Field(None, max_length=4_000_000, description="녹음 파일(base64). stt=openai")
    text: str | None = Field(None, max_length=200, description="브라우저가 인식한 글자. stt=browser")
    mime_type: str = Field("audio/webm", max_length=50)


class VoiceTtsRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=300)


class VoiceReplyResponse(BaseModel):
    success: bool
    message: str
    reply_text: str | None = None
    audio_b64: str | None = Field(None, description="mp3 (base64)")
    phase: str | None = Field(None, description="collecting | confirming | confirmed | canceled")
    intent: str | None = None
    transcript: str | None = Field(None, description="음성 인식 결과")
    should_show_qr: bool = False
    fuel_type: str | None = None
    amount: int | None = None
    liters: float | None = None


class VoiceTtsResponse(BaseModel):
    success: bool
    message: str
    audio_b64: str | None = None


# ---- 관리자 호출 ----
class AlertCreateRequest(BaseModel):
    kind: Literal["help", "emergency"] = Field(..., description="help(도움 요청) | emergency(긴급 정지 화면의 관리자 호출)")
    line_num: Literal[1, 2]
    car_num: str | None = Field(None, max_length=20)
    message: str | None = Field(None, max_length=255)


class AlertItem(BaseModel):
    id: int
    kind: str = Field(..., description="help | emergency | fault(로봇 주유 실패, 서버가 자동 생성)")
    line_num: int
    car_num: str | None
    message: str | None
    status: str = Field(..., description="open(호출됨) | acknowledged(관리자 확인) | resolved(처리 끝)")
    created_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None


class AlertResponse(BaseModel):
    success: bool
    message: str
    alert: AlertItem | None = None


class AlertListResponse(BaseModel):
    success: bool
    message: str
    alerts: list[AlertItem] = []


# ---- 긴급 정지 ----
class RobotStopRequest(BaseModel):
    line_num: Literal[1, 2]
    car_num: str | None = Field(None, max_length=20)


class RobotStopAckRequest(BaseModel):
    stopped: bool = Field(..., description="로봇 정지 서비스(/robo_shot/robot/stop)의 success 그대로")
    message: str | None = Field(None, max_length=255)


class RobotStopItem(BaseModel):
    id: int
    line_num: int
    car_num: str | None
    status: str = Field(..., description="requested(응답 대기) | confirmed(로봇이 멈춤 확인) | failed(정지 실패) | released(해제)")
    message: str | None
    requested_at: datetime
    acked_at: datetime | None
    released_at: datetime | None


class RobotStopResponse(BaseModel):
    success: bool
    message: str
    stop: RobotStopItem | None = None


# ---- 상황 인식 맞춤형 광고 추천 ----

AdItemSchema = AdItem


class AdCatalogUpsertRequest(BaseModel):
    items: list[AdItem] = Field(..., min_length=1, description="ChromaDB에 upsert할 광고 데이터 목록")


class AdCatalogUpsertResponse(BaseModel):
    success: bool
    message: str
    upserted_count: int = 0
    total_count: int = 0


class AdCatalogListResponse(BaseModel):
    success: bool
    message: str
    total_count: int = 0
    items: list[AdItem] = []


class AdSearchResponse(BaseModel):
    success: bool
    message: str
    query: str
    matches: list[MatchedAd] = []


class AdContextOverrideRequest(ContextOverride):
    pass


class AdContextResponse(BaseModel):
    success: bool
    message: str
    context: EnvironmentContext


class AdTriggerRequest(BaseModel):
    session_id: str = Field(..., min_length=1, max_length=100, description="추천 세션 ID (예: 차량번호 또는 방문 세션)")
    car_num: str | None = Field(default=None, max_length=20, description="차량 번호")
    line_num: Literal[1, 2] | None = Field(default=None, description="광고를 표시할 주유 라인 번호 (1: 카메라 가까운 앞라인, 2: 카메라 먼 뒷라인)")
    image_b64: str | None = Field(default=None, max_length=10_000_000, description="관제 캠 스냅샷(base64)")
    car_bbox: tuple[int, int, int, int] | None = Field(
        default=None,
        description="선택: 전체 프레임 내 대상 차량 바운딩 박스 [x1, y1, x2, y2]",
    )
    top_k: int = Field(default=1, ge=1, le=10, description="벡터 검색 상위 K건")


class AdRecommendationResponse(BaseModel):
    success: bool
    message: str
    recommendation: AdRecommendation | None = None
