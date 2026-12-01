import asyncio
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
    ListRobotActionsUseCase,
    UpdateRobotActionUseCase,
)
from src.application.alert.use_cases import (
    AcknowledgeAlertUseCase,
    ListAlertsUseCase,
    RaiseAlertUseCase,
    ResolveAlertUseCase,
)
from src.application.dev.use_cases import ResetDataUseCase
from src.application.robot_stop.use_cases import (
    AckStopUseCase,
    GetActiveStopUseCase,
    MarkResetUseCase,
    ReleaseStopUseCase,
    RequestStopUseCase,
)
from src.application.fuel_price.service import FuelPriceService
from src.application.voice.order_agent import DialogOrderAgent
from src.application.voice.ports import VoiceServiceError
from src.application.voice.use_cases import VoiceOrderService, VoiceSessions
from src.core.config import settings
from src.domain.car.value_objects import FuelType
from src.domain.voice.order_dialog import OrderDialog
from src.infrastructure.db.session import get_session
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


def get_robot_task_use_case(session: AsyncSession = Depends(get_session)) -> GetRobotTaskUseCase:
    return GetRobotTaskUseCase(SqlAlchemyUnitOfWork(session), unit_prices=fuel_prices.unit_prices())


def get_create_robot_action_use_case(session: AsyncSession = Depends(get_session)) -> CreateRobotActionUseCase:
    return CreateRobotActionUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_update_robot_action_use_case(session: AsyncSession = Depends(get_session)) -> UpdateRobotActionUseCase:
    return UpdateRobotActionUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_list_robot_actions_use_case(session: AsyncSession = Depends(get_session)) -> ListRobotActionsUseCase:
    return ListRobotActionsUseCase(SqlAlchemyUnitOfWork(session))


def get_reset_data_use_case(session: AsyncSession = Depends(get_session)) -> ResetDataUseCase:
    return ResetDataUseCase(SqlAlchemyUnitOfWork(session))


# ---- 긴급 정지 ----
def get_request_stop_use_case(session: AsyncSession = Depends(get_session)) -> RequestStopUseCase:
    return RequestStopUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_ack_stop_use_case(session: AsyncSession = Depends(get_session)) -> AckStopUseCase:
    return AckStopUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_release_stop_use_case(session: AsyncSession = Depends(get_session)) -> ReleaseStopUseCase:
    return ReleaseStopUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


def get_mark_reset_use_case(session: AsyncSession = Depends(get_session)) -> MarkResetUseCase:
    return MarkResetUseCase(SqlAlchemyUnitOfWork(session), clock=now_local)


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

