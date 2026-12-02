"""음성 주유 주문 대화 에이전트 러너.

- action == "start": 차량 ready 진입 시 초기 세션 생성 및 첫 안내 멘트 반환
- action == "turn":  운전자 STT 1턴 처리(의도·슬롯 추출 → 복창/확인 → QR 승인)

도메인 안전 규칙(고객 '네' 승인 전에는 should_save_fuel_type/should_show_qr=False)은
주입받은 OrderDialog가 그대로 강제한다.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal, TypedDict

from src.application.voice.ports import AgentStep, VoiceServiceError
from src.domain.voice.order_dialog import OrderDialog
from src.domain.voice.value_objects import SessionState


class OrderAgentInput(TypedDict, total=False):
    """주문 대화 에이전트 입력 페이로드."""

    action: Literal["start", "turn"]
    car_num: str
    saved_fuel_type: str | None
    session: SessionState | None
    user_text: str
    fuel_prices: dict[str, int]


def build_order_agent_runner(dialog: OrderDialog) -> Callable[[OrderAgentInput], AgentStep]:
    """OrderDialog 기반 동기 주문 대화 에이전트 러너 함수를 반환한다."""

    def run_order_agent(payload: OrderAgentInput) -> AgentStep:
        action = payload.get("action", "turn")
        if action == "start":
            session_state = SessionState.start(
                payload["car_num"],
                payload.get("saved_fuel_type"),
            )
            return AgentStep(
                reply_text=dialog.initial_greeting(session_state),
                phase=session_state.phase,
                session=session_state,
            )

        session_state = payload.get("session")
        if session_state is None:
            session_state = SessionState.start(
                payload["car_num"],
                payload.get("saved_fuel_type"),
            )
        user_text = payload.get("user_text", "")
        fuel_prices = payload.get("fuel_prices") or {}
        try:
            result = dialog.process_turn(session_state, user_text, fuel_prices=fuel_prices)
        except Exception as exc:  # noqa: BLE001 - LLM·네트워크 오류는 음성 서비스 오류로 알린다
            raise VoiceServiceError(f"AI 에이전트 오류: {exc}") from exc

        order = result.confirmed_order
        return AgentStep(
            reply_text=result.reply_text,
            phase=result.phase,
            intent=result.intent,
            should_save_fuel_type=result.should_save_fuel_type,
            should_show_qr=result.should_show_qr,
            fuel_type=order.fuel_type if order else None,
            amount=order.amount if order else None,
            liters=order.liters if order else None,
            session=result.state,
        )

    return run_order_agent
