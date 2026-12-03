"""LangGraph 단일 Supervisor + ad_agent + order_agent 단위·통합 테스트."""

from __future__ import annotations

from datetime import datetime
from typing import TypedDict

import pytest
from langgraph.graph import END, START, StateGraph

from src.application.ad.context_service import ContextService
from src.application.ad.ports import WeatherReading
from src.application.agents import (
    EVENT_CAR_ENTERED,
    EVENT_VOICE_START,
    EVENT_VOICE_TURN,
    build_ad_agent_runner,
    build_order_agent_runner,
    build_supervisor_graph,
)
from src.application.voice.order_agent import DialogOrderAgent
from src.application.voice.ports import VoiceServiceError
from src.domain.ad.value_objects import AdItem, EnvironmentContext, MatchedAd, SituationAnalysis
from src.domain.voice.order_dialog import OrderDialog
from src.domain.voice.value_objects import OrderExtraction


class _FakeWeatherClient:
    async def fetch(self, latitude: float, longitude: float) -> WeatherReading:
        return WeatherReading(temperature_c=15.0, weather_code=61, weather_label="비")


class _FakeAdStore:
    def __init__(self, items: list[MatchedAd]) -> None:
        self._items = items

    def upsert_ads(self, ads: list[AdItem]) -> int:
        return len(ads)

    def list_ads(self) -> list[AdItem]:
        return [m.ad for m in self._items]

    def count(self) -> int:
        return len(self._items)

    def search(self, query: str, top_k: int = 1) -> list[MatchedAd]:
        return self._items[:top_k]


class _FakeAdLLM:
    def __init__(self, tts_text: str = "비 오는 날 시야 확보를 위해 발수 와이퍼를 추천합니다.") -> None:
        self._tts_text = tts_text
        self.tts_called = 0

    async def analyze_situation(
        self,
        image_bytes: bytes | None,
        context: EnvironmentContext,
        line_num: int | None = None,
    ) -> SituationAnalysis:
        return SituationAnalysis(
            vehicle_type="SUV",
            vehicle_features=["검은색"],
            situation_summary="비 오는 오전 SUV 방문",
            search_query="빗길 시야 확보 발수 와이퍼",
        )

    async def generate_tts_message(
        self,
        analysis: SituationAnalysis,
        matched_ad: MatchedAd,
        context: EnvironmentContext,
    ) -> str:
        self.tts_called += 1
        return self._tts_text


class _FakeOrderExtractor:
    def __init__(self, extractions: list[OrderExtraction]) -> None:
        self._extractions = list(extractions)

    def extract(self, prompt_inputs) -> OrderExtraction:
        return self._extractions.pop(0)


class _BrokenOrderExtractor:
    def extract(self, prompt_inputs) -> OrderExtraction:
        raise RuntimeError("llm down")


def _sample_matched_ad() -> MatchedAd:
    return MatchedAd(
        ad=AdItem(
            id="ad-wiper",
            search_document="비 오는 날 발수 와이퍼",
            product_name="실리콘 발수 와이퍼",
            category="차량용품",
            price=15000,
            image_url="/static/ads/wiper.jpg",
            video_url="",
            ad_copy_hint="빗길 시야 확보",
            fallback_tts_template="실리콘 발수 와이퍼를 만나보세요.",
        ),
        similarity=0.92,
        distance=0.08,
    )


@pytest.mark.asyncio
async def test_supervisor_routes_car_entered_and_voice_events():
    now = datetime(2026, 12, 2, 10, 0, 0)
    context_service = ContextService(weather_client=_FakeWeatherClient(), clock=lambda: now)
    ad_llm = _FakeAdLLM()
    ad_agent = build_ad_agent_runner(
        context_service=context_service,
        store=_FakeAdStore([_sample_matched_ad()]),
        llm=ad_llm,
        clock=lambda: now,
    )

    extractor = _FakeOrderExtractor(
        [
            OrderExtraction(intent="order", fuel_type="휘발유", amount=50000),
            OrderExtraction(intent="confirm"),
        ]
    )
    order_agent_runner = build_order_agent_runner(OrderDialog(extractor))
    supervisor = build_supervisor_graph(ad_agent=ad_agent, order_agent=order_agent_runner)

    assert set(supervisor.nodes.keys()) == {"__start__", "supervisor", "ad_agent", "order_agent"}

    # 1) car_entered -> ad_agent
    ad_out = await supervisor.ainvoke(
        {
            "event_type": EVENT_CAR_ENTERED,
            "session_id": "12가3456",
            "car_num": "12가3456",
            "line_num": 1,
            "ad_input": {
                "session_id": "12가3456",
                "image_bytes": None,
                "car_num": "12가3456",
                "line_num": 1,
                "car_bbox": None,
                "top_k": 1,
                "created_at": now,
            },
        }
    )
    assert ad_out["route"] == "ad_agent"
    rec = ad_out["ad_recommendation"]
    assert rec is not None
    assert rec.status == "completed"
    assert rec.matched_ad is not None
    assert rec.matched_ad.ad.product_name == "실리콘 발수 와이퍼"
    assert ad_llm.tts_called == 1

    # 2) voice_start & voice_turn -> order_agent (via DialogOrderAgent)
    order_agent = DialogOrderAgent(OrderDialog(extractor), supervisor=supervisor)
    s0 = order_agent.start("12가3456", saved_fuel_type=None)
    assert s0.phase == "collecting"

    s1 = order_agent.turn(s0.session, "휘발유 5만원", {"휘발유": 1700, "경유": 1600})
    assert s1.phase == "confirming"
    assert s1.should_show_qr is False

    s2 = order_agent.turn(s1.session, "네", {"휘발유": 1700, "경유": 1600})
    assert s2.phase == "confirmed"
    assert s2.should_show_qr is True
    assert s2.fuel_type == "휘발유"
    assert s2.amount == 50000


@pytest.mark.asyncio
async def test_ad_agent_skips_llm_tts_when_no_match():
    now = datetime(2026, 12, 2, 10, 0, 0)
    context_service = ContextService(weather_client=_FakeWeatherClient(), clock=lambda: now)
    ad_llm = _FakeAdLLM()
    ad_agent = build_ad_agent_runner(
        context_service=context_service,
        store=_FakeAdStore([]),
        llm=ad_llm,
        clock=lambda: now,
    )

    rec = await ad_agent(
        {
            "session_id": "empty-1",
            "image_bytes": None,
            "car_num": "99하9999",
            "line_num": 2,
            "car_bbox": None,
            "top_k": 1,
            "created_at": now,
        }
    )
    assert rec.status == "fallback"
    assert rec.matched_ad is None
    assert rec.used_fallback_tts is True
    assert ad_llm.tts_called == 0


def test_order_agent_wraps_errors_in_voice_service_error():
    agent = DialogOrderAgent(OrderDialog(_BrokenOrderExtractor()))
    s0 = agent.start("12가3456", None)
    with pytest.raises(VoiceServiceError):
        agent.turn(s0.session, "휘발유 3만원", {"휘발유": 1700, "경유": 1600})


@pytest.mark.asyncio
async def test_supervisor_supports_extra_agent_extension_and_rejects_unknown_event():
    class _CsState(TypedDict, total=False):
        question: str
        answer: str

    def answer_cs(state: _CsState) -> _CsState:
        return {"answer": f"안내: {state['question']}"}

    cs_builder = StateGraph(_CsState)
    cs_builder.add_node("answer_cs", answer_cs)
    cs_builder.add_edge(START, "answer_cs")
    cs_builder.add_edge("answer_cs", END)
    cs_graph = cs_builder.compile()

    def safety_notice(payload: dict) -> dict:
        return {"notice": f"안전 안내: {payload['zone']}"}

    supervisor = build_supervisor_graph(
        extra_agents={
            "cs_inquiry": cs_graph,
            "safety_notice": safety_notice,
        }
    )

    out_subgraph = await supervisor.ainvoke(
        {
            "event_type": "cs_inquiry",
            "extra_input": {"question": "영수증은 어디서 보나요?"},
        }
    )
    assert out_subgraph["route"] == "extra_cs_inquiry"
    assert out_subgraph["extra_output"]["answer"] == "안내: 영수증은 어디서 보나요?"

    out_callable = await supervisor.ainvoke(
        {
            "event_type": "safety_notice",
            "extra_input": {"zone": "1번 주유기"},
        }
    )
    assert out_callable["route"] == "extra_safety_notice"
    assert out_callable["extra_output"]["notice"] == "안전 안내: 1번 주유기"

    with pytest.raises(ValueError, match="지원하지 않는 Supervisor event_type"):
        await supervisor.ainvoke({"event_type": "unknown_event"})
