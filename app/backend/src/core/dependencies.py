import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.application.car.use_cases import (
    CompleteFuelingUseCase,
    GetRobotTaskUseCase,
    LeaveCarUseCase,
    ListCarsUseCase,
    OrderFuelTypeUseCase,
    PayUseCase,
    VisitCarUseCase,
)
from src.application.robot_action.use_cases import (
    CreateRobotActionUseCase,
    GetTodayStatsUseCase,
    ListRobotActionsUseCase,
    UpdateRobotActionUseCase,
)
from src.application.robot_action_log.use_cases import CreateRobotActionLogUseCase, ListRobotActionLogsUseCase
from src.application.alert.use_cases import (
    AcknowledgeAlertUseCase,
    ListAlertsUseCase,
    RaiseAlertUseCase,
    ResolveAlertUseCase,
)
from src.application.dev.use_cases import ResetDataUseCase
from src.application.robot_link.heartbeat import RobotHeartbeat
from src.application.robot_stop.use_cases import (
    AckStopUseCase,
    GetActiveStopUseCase,
    ReleaseStopUseCase,
    ReportResetUseCase,
    RequestStopUseCase,
)
from src.application.fuel_price.service import FuelPriceService
from src.application.voice.order_agent import DialogOrderAgent
from src.application.voice.ports import VoiceServiceError
from src.application.voice.use_cases import VoiceOrderService, VoiceSessions
from src.core.config import settings
from src.domain.car.value_objects import FuelType
from src.domain.voice.order_dialog import OrderDialog
from src.infrastructure.db.session import SessionLocal, get_session
from src.infrastructure.db.unit_of_work import SqlAlchemyUnitOfWork

# 주유 대기열(ready/waiting) 판단을 한 번에 하나씩만 하도록 막는 잠금. 프로세스 1개 기준.
_queue_lock = asyncio.Lock()


def now_local() -> datetime:
    return datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None, microsecond=0)


def get_visit_car_use_case(session: AsyncSession = Depends(get_session)) -> VisitCarUseCase:
    return VisitCarUseCase(
        SqlAlchemyUnitOfWork(session),
        clock=now_local,
        queue_lock=_queue_lock,
        done_window=timedelta(seconds=settings.done_redetect_window_seconds),
    )


def get_complete_fueling_use_case(session: AsyncSession = Depends(get_session)) -> CompleteFuelingUseCase:
    return CompleteFuelingUseCase(SqlAlchemyUnitOfWork(session), clock=now_local, queue_lock=_queue_lock)


def get_leave_car_use_case(session: AsyncSession = Depends(get_session)) -> LeaveCarUseCase:
    return LeaveCarUseCase(SqlAlchemyUnitOfWork(session), clock=now_local, queue_lock=_queue_lock)


def get_list_cars_use_case(session: AsyncSession = Depends(get_session)) -> ListCarsUseCase:
    return ListCarsUseCase(SqlAlchemyUnitOfWork(session))


def get_order_fuel_type_use_case(session: AsyncSession = Depends(get_session)) -> OrderFuelTypeUseCase:
    return OrderFuelTypeUseCase(SqlAlchemyUnitOfWork(session))


def get_pay_use_case(session: AsyncSession = Depends(get_session)) -> PayUseCase:
    return PayUseCase(SqlAlchemyUnitOfWork(session), clock=now_local, queue_lock=_queue_lock)


def _make_fuel_price_service() -> FuelPriceService:
    source = None
    if settings.knoc_api_key:
        from src.infrastructure.fuel_price.knoc import KnocPriceSource

        source = KnocPriceSource(settings.knoc_api_key, base_url=settings.knoc_base_url)
    return FuelPriceService(
        source,
        defaults={
            FuelType.GASOLINE: settings.mock_unit_price_gasoline,
            FuelType.DIESEL: settings.mock_unit_price_diesel,
        },
        clock=now_local,
        refresh_hours=settings.fuel_price_refresh_hours,
    )


# 주유 단가 (한국석유공사 전국 평균, 1시간마다 갱신). main.py 가 서버 시작 시 갱신 루프를 돌린다.
fuel_prices = _make_fuel_price_service()


# 로봇 연결 상태 (GET /robot/task 호출 = 살아 있음). 시각은 now_local 과 같은 기준(초 단위 반올림 X)
def _now_precise() -> datetime:
    return datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None)


robot_heartbeat = RobotHeartbeat(clock=_now_precise, timeout_s=settings.robot_link_timeout_seconds)


def get_robot_heartbeat() -> RobotHeartbeat:
    return robot_heartbeat


def get_robot_task_use_case(session: AsyncSession = Depends(get_session)) -> GetRobotTaskUseCase:
    return GetRobotTaskUseCase(SqlAlchemyUnitOfWork(session), unit_prices=fuel_prices.unit_prices())


def get_create_robot_action_use_case(session: AsyncSession = Depends(get_session)) -> CreateRobotActionUseCase:
    return CreateRobotActionUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_update_robot_action_use_case(session: AsyncSession = Depends(get_session)) -> UpdateRobotActionUseCase:
    return UpdateRobotActionUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_today_stats_use_case(session: AsyncSession = Depends(get_session)) -> GetTodayStatsUseCase:
    return GetTodayStatsUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_list_robot_actions_use_case(session: AsyncSession = Depends(get_session)) -> ListRobotActionsUseCase:
    return ListRobotActionsUseCase(SqlAlchemyUnitOfWork(session))


def get_create_robot_action_log_use_case(session: AsyncSession = Depends(get_session)) -> CreateRobotActionLogUseCase:
    return CreateRobotActionLogUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_list_robot_action_logs_use_case(session: AsyncSession = Depends(get_session)) -> ListRobotActionLogsUseCase:
    return ListRobotActionLogsUseCase(SqlAlchemyUnitOfWork(session))


def get_reset_data_use_case(session: AsyncSession = Depends(get_session)) -> ResetDataUseCase:
    return ResetDataUseCase(SqlAlchemyUnitOfWork(session))


# ---- 긴급 정지 ----
def get_request_stop_use_case(session: AsyncSession = Depends(get_session)) -> RequestStopUseCase:
    return RequestStopUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_ack_stop_use_case(session: AsyncSession = Depends(get_session)) -> AckStopUseCase:
    return AckStopUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_report_reset_use_case(session: AsyncSession = Depends(get_session)) -> ReportResetUseCase:
    return ReportResetUseCase(SqlAlchemyUnitOfWork(session))


def get_release_stop_use_case(session: AsyncSession = Depends(get_session)) -> ReleaseStopUseCase:
    return ReleaseStopUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_active_stop_use_case(session: AsyncSession = Depends(get_session)) -> GetActiveStopUseCase:
    return GetActiveStopUseCase(SqlAlchemyUnitOfWork(session))


# ---- 관리자 호출 ----
def get_raise_alert_use_case(session: AsyncSession = Depends(get_session)) -> RaiseAlertUseCase:
    return RaiseAlertUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_acknowledge_alert_use_case(session: AsyncSession = Depends(get_session)) -> AcknowledgeAlertUseCase:
    return AcknowledgeAlertUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_resolve_alert_use_case(session: AsyncSession = Depends(get_session)) -> ResolveAlertUseCase:
    return ResolveAlertUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_list_alerts_use_case(session: AsyncSession = Depends(get_session)) -> ListAlertsUseCase:
    return ListAlertsUseCase(SqlAlchemyUnitOfWork(session))


# ---- AI 음성 주문 ----
_voice_sessions = VoiceSessions()


@lru_cache(maxsize=1)
def _voice_components():
    """OpenAI 음성 + 주문 대화 에이전트 (처음 쓸 때 한 번 만든다)."""
    if not settings.voice_ready:
        raise VoiceServiceError("AI 음성 주문이 꺼져 있습니다 (app/backend/.env 의 OPENAI_API_KEY 확인).")
    from src.infrastructure.voice.openai_order_extractor import OpenAIOrderExtractor
    from src.infrastructure.voice.openai_voice import OpenAISpeech

    speech = OpenAISpeech(
        api_key=settings.openai_api_key,
        stt_model=settings.voice_stt_model,
        tts_model=settings.voice_tts_model,
        tts_voice=settings.voice_tts_voice,
        tts_instructions=settings.voice_tts_instructions,
    )
    extractor = OpenAIOrderExtractor(api_key=settings.openai_api_key, model=settings.agent_model)
    agent = DialogOrderAgent(OrderDialog(extractor))
    return speech, agent


def voice_fuel_prices() -> dict[str, int]:
    """리터로 주문했을 때 금액 환산 단가 = 모의 주유 단가(전국 평균)와 같게."""
    return {fuel.value: round(price) for fuel, price in fuel_prices.unit_prices().items()}


def voice_unavailable_reason() -> str | None:
    """AI 음성을 쓸 수 없으면 그 이유, 쓸 수 있으면 None."""
    try:
        _voice_components()
    except VoiceServiceError as e:
        return str(e)
    except Exception as e:  # noqa: BLE001 - 에이전트 불러오기 실패 등
        return f"AI 음성 준비 실패: {e}"
    return None


def get_voice_order_service(session: AsyncSession = Depends(get_session)) -> VoiceOrderService | None:
    """쓸 수 없으면 None (라우터가 503으로 답한다)."""
    if voice_unavailable_reason() is not None:
        return None
    speech, agent = _voice_components()
    return VoiceOrderService(
        SqlAlchemyUnitOfWork(session),
        stt=speech,
        tts=speech,
        agent=agent,
        sessions=_voice_sessions,
        fuel_prices=voice_fuel_prices(),
        server_tts=settings.voice_tts_provider == "openai",
    )


# ---- 상황 인식 맞춤형 광고 추천 ----
_ad_context_service = None
_ad_sessions = None
_ad_catalog_service = None
_ad_recommendation_service = None


@asynccontextmanager
async def _open_uow():
    async with SessionLocal() as session:
        yield SqlAlchemyUnitOfWork(session)


def _try_get_ad_store():
    try:
        return get_ad_store()
    except Exception:  # noqa: BLE001 - 저장소 초기화 실패 시에도 서버 동작은 유지하고 이후 재시도
        return None


def get_ad_catalog_service():
    """MySQL ad_product 원본 관리 + ChromaDB 단방향 동기화 서비스 싱글톤."""
    global _ad_catalog_service
    if _ad_catalog_service is None:
        from src.application.ad.catalog_service import AdCatalogService

        _ad_catalog_service = AdCatalogService(
            uow_factory=_open_uow,
            store_provider=_try_get_ad_store,
            clock=now_local,
        )
    return _ad_catalog_service


def get_ad_context_service():
    """로컬 KST 시간 + 1시간 캐시 Open-Meteo 날씨 컨텍스트 싱글톤."""
    global _ad_context_service
    if _ad_context_service is None:
        from src.application.ad.context_service import ContextService
        from src.infrastructure.ad.open_meteo import OpenMeteoWeatherClient

        _ad_context_service = ContextService(
            weather_client=OpenMeteoWeatherClient(
                timeout=settings.ad_weather_timeout_seconds,
                timezone=settings.timezone,
            ),
            clock=now_local,
            latitude=settings.ad_weather_latitude,
            longitude=settings.ad_weather_longitude,
            ttl_seconds=settings.ad_weather_cache_ttl_seconds,
            default_temperature_c=settings.ad_weather_default_temp_c,
            default_weather_label=settings.ad_weather_default_label,
        )
    return _ad_context_service


def get_ad_embedder():
    """intfloat/multilingual-e5-small 싱글톤 임베딩 래퍼."""
    from src.infrastructure.ad.e5_embedder import E5Embedder

    return E5Embedder.get_instance(settings.ad_embedding_model)


@lru_cache(maxsize=1)
def get_ad_store():
    """ChromaDB 영구 광고 저장소 싱글톤."""
    from src.infrastructure.ad.chroma_store import ChromaAdStore

    return ChromaAdStore(
        embedder=get_ad_embedder(),
        persist_dir=settings.ad_chroma_dir,
        collection_name=settings.ad_chroma_collection,
    )


def get_ad_llm():
    """OPENAI_MODEL 환경변수가 주입된 OpenAI 광고 추천 LLM 어댑터 (키가 없으면 None)."""
    if not settings.openai_api_key:
        return None
    from src.infrastructure.ad.openai_recommender import OpenAIAdRecommender

    return OpenAIAdRecommender(
        api_key=settings.openai_api_key,
        model=settings.openai_model,
        image_max_width=settings.ad_image_max_width,
    )


def preload_ad_embedder() -> None:
    """서버 시작 시 임베딩 모델을 1회 선로딩한다."""
    embedder = get_ad_embedder()
    embedder.preload()


def get_ad_recommendation_service():
    """비동기·비차단 광고 추천 서비스 싱글톤."""
    global _ad_sessions, _ad_recommendation_service
    if _ad_recommendation_service is None:
        from src.application.ad.recommendation_service import AdRecommendationService, AdSessionStore

        if _ad_sessions is None:
            _ad_sessions = AdSessionStore()

        store = None
        try:
            store = get_ad_store()
        except Exception:  # noqa: BLE001 - 저장소 초기화 실패 시에도 서버 동작은 유지
            store = None

        _ad_recommendation_service = AdRecommendationService(
            context_service=get_ad_context_service(),
            store=store,
            llm=get_ad_llm(),
            clock=now_local,
            sessions=_ad_sessions,
            catalog_service=get_ad_catalog_service(),
            analysis_timeout_seconds=settings.ad_analysis_timeout_seconds,
            tts_timeout_seconds=settings.ad_tts_timeout_seconds,
        )
    return _ad_recommendation_service


def get_agent_supervisor():
    """주문 에이전트 + 광고 추천 에이전트를 묶은 통합 LangGraph Supervisor를 반환한다."""
    from src.application.agents.supervisor import build_supervisor_graph

    ad_service = get_ad_recommendation_service()
    order_runner = None
    try:
        _, order_agent = _voice_components()
        order_runner = order_agent.order_agent
    except Exception:  # noqa: BLE001 - 음성 미설정 시에도 광고 에이전트만으로 Supervisor 구성 가능
        order_runner = None

    return build_supervisor_graph(
        ad_agent=ad_service.ad_agent,
        order_agent=order_runner,
    )
