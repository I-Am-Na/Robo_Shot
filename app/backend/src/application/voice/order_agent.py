"""주문 대화(domain OrderDialog)를 VoiceOrderService 가 쓰는 ConversationAgent 약속에 맞춘다.

예전에는 app/agent 패키지를 sys.path 로 불러왔다(infrastructure/voice/team_agent.py).
지금은 대화 규칙이 domain/voice 에 있고, 발화 분석기(LLM)는 바깥에서 주입한다.
"""

from typing import Any

from src.application.voice.ports import AgentStep, VoiceServiceError
from src.domain.voice.order_dialog import OrderDialog
from src.domain.voice.value_objects import SessionState


class DialogOrderAgent:
    def __init__(self, dialog: OrderDialog):
        self._dialog = dialog

    def start(self, car_num: str, saved_fuel_type: str | None) -> AgentStep:
        state = SessionState.start(car_num, saved_fuel_type)
        return AgentStep(reply_text=self._dialog.initial_greeting(state), phase=state.phase, session=state)

    def turn(self, session: Any, user_text: str, fuel_prices: dict[str, int]) -> AgentStep:
        try:
            result = self._dialog.process_turn(session, user_text, fuel_prices=fuel_prices)
        except Exception as e:  # noqa: BLE001 - LLM·네트워크 오류는 음성 서비스 오류로 알린다
            raise VoiceServiceError(f"AI 에이전트 오류: {e}") from e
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
