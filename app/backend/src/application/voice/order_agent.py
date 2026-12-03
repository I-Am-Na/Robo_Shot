"""주문 대화(domain OrderDialog)를 LangGraph Supervisor / order_agent로 실행한다.

ConversationAgent 포트(start, turn)를 그대로 유지하므로 VoiceOrderService와
FastAPI 라우터는 내부가 LangGraph인지 알 필요 없이 동일하게 동작한다.
"""

from typing import Any

from src.application.agents.order_agent import build_order_agent_runner
from src.application.agents.supervisor import (
    EVENT_VOICE_START,
    EVENT_VOICE_TURN,
    build_supervisor_graph,
)
from src.application.voice.ports import AgentStep
from src.domain.voice.order_dialog import OrderDialog


class DialogOrderAgent:
    def __init__(self, dialog: OrderDialog, *, supervisor: Any | None = None):
        self._dialog = dialog
        self._order_agent = build_order_agent_runner(dialog)
        self._supervisor = supervisor or build_supervisor_graph(order_agent=self._order_agent)

    @property
    def order_agent(self):
        return self._order_agent

    @property
    def supervisor_graph(self):
        return self._supervisor

    def start(self, car_num: str, saved_fuel_type: str | None) -> AgentStep:
        out = self._supervisor.invoke(
            {
                "event_type": EVENT_VOICE_START,
                "car_num": car_num,
                "order_input": {
                    "action": "start",
                    "car_num": car_num,
                    "saved_fuel_type": saved_fuel_type,
                },
            }
        )
        return out["order_step"]

    def turn(self, session: Any, user_text: str, fuel_prices: dict[str, int]) -> AgentStep:
        car_num = getattr(session, "car_num", "")
        out = self._supervisor.invoke(
            {
                "event_type": EVENT_VOICE_TURN,
                "car_num": car_num,
                "order_input": {
                    "action": "turn",
                    "car_num": car_num,
                    "session": session,
                    "user_text": user_text,
                    "fuel_prices": fuel_prices,
                },
            }
        )
        return out["order_step"]
