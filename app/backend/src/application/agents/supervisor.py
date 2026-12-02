"""Robo Shot 멀티 에이전트 최상위 LangGraph Supervisor.

구조:
  START
    → supervisor_route (이벤트 기반 결정론적 라우팅 — 불필요한 LLM 비용/지연 없음)
        ├─ "ad_agent"    → AdSubgraph    (비차단 백그라운드 맞춤 광고 추천)
        ├─ "order_agent" → OrderSubgraph (실시간 멀티턴 음성 주문 대화)
        └─ "<extra>"     → 추후 확장 Subgraph (CS·안전·운영 안내 등)
  END

새 에이전트를 추가할 때는 독립 Subgraph를 만든 뒤 `extra_agents`에 등록하면
기존 주문·광고 Subgraph 코드를 건드리지 않고 확장할 수 있다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from src.application.agents.ad_subgraph import AdGraphState
from src.application.agents.order_subgraph import OrderGraphState
from src.application.voice.ports import AgentStep
from src.domain.ad.value_objects import AdRecommendation, LineNum

EVENT_CAR_ENTERED = "car_entered"
EVENT_VOICE_START = "voice_start"
EVENT_VOICE_TURN = "voice_turn"


class SupervisorState(TypedDict, total=False):
    """최상위 Supervisor 공통 상태.

    각 Subgraph의 세부 상태(AdGraphState, OrderGraphState)는 격리하고,
    Supervisor는 라우팅 키와 공통 메타데이터만 관리한다.
    """

    event_type: str
    route: str
    car_num: str | None
    line_num: LineNum | None
    session_id: str | None

    ad_input: AdGraphState
    ad_recommendation: AdRecommendation | None

    order_input: OrderGraphState
    order_step: AgentStep | None

    extra_input: dict[str, Any]
    extra_output: Any


def build_supervisor_graph(
    *,
    ad_graph: Any | None = None,
    order_graph: Any | None = None,
    extra_agents: Mapping[str, Any] | None = None,
):
    """등록된 Subgraph들을 이벤트 기반으로 라우팅하는 Supervisor 그래프를 빌드한다."""
    extras = dict(extra_agents or {})

    route_map: dict[str, str] = {}
    if ad_graph is not None:
        route_map["ad_agent"] = "ad_agent"
    if order_graph is not None:
        route_map["order_agent"] = "order_agent"
    for event_name in extras:
        node_name = f"extra_{event_name}"
        route_map[node_name] = node_name

    def supervisor_route(state: SupervisorState) -> SupervisorState:
        event_type = state.get("event_type", "")
        if event_type == EVENT_CAR_ENTERED:
            if ad_graph is None:
                raise ValueError("ad_graph가 Supervisor에 등록되지 않았습니다.")
            return {"route": "ad_agent"}
        if event_type in (EVENT_VOICE_START, EVENT_VOICE_TURN):
            if order_graph is None:
                raise ValueError("order_graph가 Supervisor에 등록되지 않았습니다.")
            return {"route": "order_agent"}
        if event_type in extras:
            return {"route": f"extra_{event_type}"}
        raise ValueError(f"지원하지 않는 Supervisor event_type입니다: {event_type!r}")

    def select_next(state: SupervisorState) -> str:
        return state["route"]

    graph = StateGraph(SupervisorState)
    graph.add_node("supervisor_route", supervisor_route)

    if ad_graph is not None:
        async def ad_agent(state: SupervisorState) -> SupervisorState:
            result = await ad_graph.ainvoke(state["ad_input"])
            return {"ad_recommendation": result["recommendation"]}

        graph.add_node("ad_agent", ad_agent)
        graph.add_edge("ad_agent", END)

    if order_graph is not None:
        def order_agent(state: SupervisorState) -> SupervisorState:
            result = order_graph.invoke(state["order_input"])
            return {"order_step": result["step"]}

        graph.add_node("order_agent", order_agent)
        graph.add_edge("order_agent", END)

    for event_name, subgraph in extras.items():
        node_name = f"extra_{event_name}"

        async def _extra_node(state: SupervisorState, _sg=subgraph) -> SupervisorState:
            payload = state.get("extra_input") or {}
            if hasattr(_sg, "ainvoke"):
                out = await _sg.ainvoke(payload)
            else:
                out = _sg.invoke(payload)
            return {"extra_output": out}

        graph.add_node(node_name, _extra_node)
        graph.add_edge(node_name, END)

    graph.add_edge(START, "supervisor_route")
    if route_map:
        graph.add_conditional_edges("supervisor_route", select_next, route_map)
    else:
        graph.add_edge("supervisor_route", END)

    return graph.compile()
