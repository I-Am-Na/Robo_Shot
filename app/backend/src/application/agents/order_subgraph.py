"""음성 주유 주문 대화 LangGraph Subgraph.

노드 흐름:
  START
    → [조건부 분기: action]
        ├─ start_session  (차량 ready 진입 시 초기 세션 생성 및 첫 안내 멘트)
        └─ process_turn   (운전자 STT 1턴 처리: 의도·슬롯 추출 → 복창/확인 → QR 승인)
  END

도메인 안전 규칙(고객 '네' 승인 전에는 should_save_fuel_type/should_show_qr=False)은
주입받은 OrderDialog가 그대로 강제한다.
"""

from __future__ import annotations

from typing import Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from src.application.voice.ports import AgentStep, VoiceServiceError
from src.domain.voice.order_dialog import OrderDialog
from src.domain.voice.value_objects import SessionState


class OrderGraphState(TypedDict, total=False):
    """주문 대화 Subgraph 내부 상태."""

    # 입력
    action: Literal["start", "turn"]
    car_num: str
    saved_fuel_type: str | None
    session: SessionState | None
    user_text: str
    fuel_prices: dict[str, int]

    # 출력
    step: AgentStep


def build_order_subgraph(dialog: OrderDialog):
    """OrderDialog 기반 음성 주문 대화 Subgraph를 컴파일해 반환한다."""

    def route_action(state: OrderGraphState) -> Literal["start_session", "process_turn"]:
        action = state.get("action", "turn")
        if action == "start":
            return "start_session"
        return "process_turn"

    def start_session(state: OrderGraphState) -> OrderGraphState:
        car_num = state["car_num"]
        saved_fuel_type = state.get("saved_fuel_type")
        session_state = SessionState.start(car_num, saved_fuel_type)
        step = AgentStep(
            reply_text=dialog.initial_greeting(session_state),
            phase=session_state.phase,
            session=session_state,
        )
        return {"session": session_state, "step": step}

    def process_turn(state: OrderGraphState) -> OrderGraphState:
        session_state = state.get("session")
        if session_state is None:
            session_state = SessionState.start(state["car_num"], state.get("saved_fuel_type"))
        user_text = state.get("user_text", "")
        fuel_prices = state.get("fuel_prices") or {}
        try:
            result = dialog.process_turn(session_state, user_text, fuel_prices=fuel_prices)
        except Exception as exc:  # noqa: BLE001 - LLM·네트워크 오류는 음성 서비스 오류로 알린다
            raise VoiceServiceError(f"AI 에이전트 오류: {exc}") from exc

        order = result.confirmed_order
        step = AgentStep(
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
        return {"session": result.state, "step": step}

    graph = StateGraph(OrderGraphState)
    graph.add_node("start_session", start_session)
    graph.add_node("process_turn", process_turn)

    graph.add_conditional_edges(
        START,
        route_action,
        {
            "start_session": "start_session",
            "process_turn": "process_turn",
        },
    )
    graph.add_edge("start_session", END)
    graph.add_edge("process_turn", END)

    return graph.compile()
