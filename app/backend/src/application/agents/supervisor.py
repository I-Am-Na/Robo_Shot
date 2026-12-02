"""Robo Shot 멀티 에이전트 LangGraph Supervisor.

구조:
  START
    → supervisor (이벤트 기반 결정론적 라우팅 — 불필요한 LLM 비용/지연 없음)
        ├─ "ad_agent"    → 광고 추천 에이전트 (비차단 백그라운드 맞춤 광고 추천)
        ├─ "order_agent" → 주문 에이전트 (실시간 멀티턴 음성 주문 대화)
        └─ "<extra>"     → 추후 확장 에이전트 (일반 함수 또는 Subgraph)
  END

새 에이전트를 추가할 때는 함수 또는 독립 Subgraph를 만든 뒤 `extra_agents`에 등록하면
기존 주문·광고 에이전트 코드를 건드리지 않고 확장할 수 있다.
"""

from __future__ import annotations

from collections.abc import Mapping
import inspect
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from src.application.agents.ad_agent import AdAgentInput
from src.application.agents.order_agent import OrderAgentInput
from src.application.voice.ports import AgentStep
from src.domain.ad.value_objects import AdRecommendation, LineNum

EVENT_CAR_ENTERED = "car_entered"
EVENT_VOICE_START = "voice_start"
EVENT_VOICE_TURN = "voice_turn"


class SupervisorState(TypedDict, total=False):
    """최상위 Supervisor 공통 상태."""

    event_type: str
    route: str
    car_num: str | None
    line_num: LineNum | None
    session_id: str | None

    ad_input: AdAgentInput
    ad_recommendation: AdRecommendation | None

    order_input: OrderAgentInput
    order_step: AgentStep | None

    extra_input: dict[str, Any]
    extra_output: Any


def build_supervisor_graph(
    *,
    ad_agent: Any | None = None,
    order_agent: Any | None = None,
    extra_agents: Mapping[str, Any] | None = None,
):
    """등록된 에이전트들을 이벤트 기반으로 라우팅하는 단일 Supervisor 그래프를 빌드한다."""
    extras = dict(extra_agents or {})

    route_map: dict[str, str] = {}
    if ad_agent is not None:
        route_map["ad_agent"] = "ad_agent"
    if order_agent is not None:
        route_map["order_agent"] = "order_agent"
    for event_name in extras:
        node_name = f"extra_{event_name}"
        route_map[node_name] = node_name

    def supervisor(state: SupervisorState) -> SupervisorState:
        event_type = state.get("event_type", "")
        if event_type == EVENT_CAR_ENTERED:
            if ad_agent is None:
                raise ValueError("ad_agent가 Supervisor에 등록되지 않았습니다.")
            return {"route": "ad_agent"}
        if event_type in (EVENT_VOICE_START, EVENT_VOICE_TURN):
            if order_agent is None:
                raise ValueError("order_agent가 Supervisor에 등록되지 않았습니다.")
            return {"route": "order_agent"}
        if event_type in extras:
            return {"route": f"extra_{event_type}"}
        raise ValueError(f"지원하지 않는 Supervisor event_type입니다: {event_type!r}")

    def select_next(state: SupervisorState) -> str:
        return state["route"]

    graph = StateGraph(SupervisorState)
    graph.add_node("supervisor", supervisor)

    if ad_agent is not None:
        async def ad_agent_node(state: SupervisorState) -> SupervisorState:
            rec = await ad_agent(state["ad_input"])
            return {"ad_recommendation": rec}

        graph.add_node("ad_agent", ad_agent_node)
        graph.add_edge("ad_agent", END)

    if order_agent is not None:
        def order_agent_node(state: SupervisorState) -> SupervisorState:
            step = order_agent(state["order_input"])
            return {"order_step": step}

        graph.add_node("order_agent", order_agent_node)
        graph.add_edge("order_agent", END)

    for event_name, agent in extras.items():
        node_name = f"extra_{event_name}"

        async def _extra_node(state: SupervisorState, _agent=agent) -> SupervisorState:
            payload = state.get("extra_input") or {}
            if hasattr(_agent, "ainvoke"):
                out = await _agent.ainvoke(payload)
            elif hasattr(_agent, "invoke"):
                out = _agent.invoke(payload)
            else:
                out = _agent(payload)
                if inspect.isawaitable(out):
                    out = await out
            return {"extra_output": out}

        graph.add_node(node_name, _extra_node)
        graph.add_edge(node_name, END)

    graph.add_edge(START, "supervisor")
    if route_map:
        graph.add_conditional_edges("supervisor", select_next, route_map)
    else:
        graph.add_edge("supervisor", END)

    return graph.compile()
