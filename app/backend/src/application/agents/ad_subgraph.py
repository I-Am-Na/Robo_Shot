"""상황 인식 맞춤형 광고 추천 LangGraph Subgraph.

노드 흐름:
  START
    → collect_context      (KST 시간 + Open-Meteo 캐시/Override + 차량 bbox 크롭)
    → analyze_situation    (gpt-4o 1차 멀티모달 상황 분석, 타임아웃/오류 시 규칙 폴백)
    → retrieve_ads         (multilingual-e5-small + ChromaDB 코사인 유사도 Top-K 검색)
    → [조건부 분기]
        ├─ generate_tts    (매칭 상품 & LLM 있음 → gpt-4o 2차 멘트 생성, 실패 시 폴백)
        └─ fallback_tts    (매칭 없음 또는 LLM 미설정 → 즉시 폴백 멘트)
    → finalize_recommendation
  END
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime
import logging
from typing import TYPE_CHECKING, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from src.domain.ad.context_rules import build_fallback_analysis, resolve_fallback_tts
from src.domain.ad.value_objects import (
    AdRecommendation,
    EnvironmentContext,
    LineNum,
    MatchedAd,
    RecommendationStatus,
    SituationAnalysis,
)
from src.infrastructure.ad.image_utils import resize_image_bytes

if TYPE_CHECKING:
    from src.application.ad.catalog_service import AdCatalogService
    from src.application.ad.context_service import ContextService
    from src.application.ad.ports import AdRecommendationLLM, AdVectorStore

logger = logging.getLogger(__name__)


class AdGraphState(TypedDict, total=False):
    """광고 추천 Subgraph 내부 상태."""

    # 입력
    session_id: str
    image_bytes: bytes | None
    car_num: str | None
    line_num: LineNum | None
    car_bbox: tuple[int, int, int, int] | None
    top_k: int
    created_at: datetime

    # 파이프라인 중간 상태
    context: EnvironmentContext | None
    prepared_image: bytes | None
    analysis: SituationAnalysis | None
    candidates: list[MatchedAd]
    matched_ad: MatchedAd | None
    tts_message: str
    used_fallback_tts: bool
    degraded: bool
    errors: list[str]

    # 최종 출력
    recommendation: AdRecommendation


def build_ad_subgraph(
    *,
    context_service: ContextService,
    store: AdVectorStore | None,
    llm: AdRecommendationLLM | None,
    clock: Callable[[], datetime],
    catalog_service: AdCatalogService | None = None,
    analysis_timeout_seconds: float = 10.0,
    tts_timeout_seconds: float = 4.0,
):
    """광고 추천 파이프라인을 LangGraph CompiledStateGraph로 빌드한다."""

    async def collect_context(state: AdGraphState) -> AdGraphState:
        context = await context_service.get_context()
        prepared_image = state.get("image_bytes")
        car_bbox = state.get("car_bbox")
        if prepared_image and car_bbox is not None:
            try:
                prepared_image = await asyncio.to_thread(
                    resize_image_bytes,
                    prepared_image,
                    bbox=car_bbox,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("차량 bbox 크롭 실패 (원본 프레임 유지): %s", exc)
        return {
            "context": context,
            "prepared_image": prepared_image,
            "errors": list(state.get("errors") or []),
            "degraded": bool(state.get("degraded", False)),
        }

    async def analyze_situation(state: AdGraphState) -> AdGraphState:
        context = state["context"]
        assert context is not None
        errors = list(state.get("errors") or [])
        degraded = bool(state.get("degraded", False))

        if llm is None:
            return {
                "analysis": build_fallback_analysis(context),
                "degraded": True,
                "errors": [*errors, "LLM 미설정(OPENAI_API_KEY 확인)"],
            }

        image_bytes = state.get("prepared_image")
        line_num = state.get("line_num")
        try:
            coro = (
                llm.analyze_situation(image_bytes, context, line_num=line_num)
                if line_num is not None
                else llm.analyze_situation(image_bytes, context)
            )
            analysis = await asyncio.wait_for(coro, timeout=analysis_timeout_seconds)
            return {"analysis": analysis, "degraded": degraded, "errors": errors}
        except TimeoutError:
            logger.warning("1차 멀티모달 상황 분석 타임아웃 (%.1fs)", analysis_timeout_seconds)
            return {
                "analysis": build_fallback_analysis(context),
                "degraded": True,
                "errors": [*errors, "상황 분석 타임아웃"],
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("1차 멀티모달 상황 분석 실패 (폴백 사용): %s", exc)
            return {
                "analysis": build_fallback_analysis(context),
                "degraded": True,
                "errors": [*errors, f"상황 분석 실패: {exc}"],
            }

    async def retrieve_ads(state: AdGraphState) -> AdGraphState:
        analysis = state["analysis"]
        assert analysis is not None
        top_k = max(1, int(state.get("top_k", 1)))
        errors = list(state.get("errors") or [])
        degraded = bool(state.get("degraded", False))

        if store is None:
            return {
                "candidates": [],
                "matched_ad": None,
                "degraded": True,
                "errors": [*errors, "광고 벡터 저장소 미초기화"],
            }

        try:
            fetch_k = max(top_k * 3, top_k) if catalog_service is not None else top_k
            raw_matches = await asyncio.to_thread(store.search, analysis.search_query, fetch_k)
            matches = (
                await catalog_service.hydrate_matches(raw_matches, top_k=top_k)
                if catalog_service is not None
                else raw_matches
            )
            return {
                "candidates": matches,
                "matched_ad": matches[0] if matches else None,
                "degraded": degraded,
                "errors": errors,
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("ChromaDB 광고 검색 실패: %s", exc)
            return {
                "candidates": [],
                "matched_ad": None,
                "degraded": True,
                "errors": [*errors, f"벡터 검색 실패: {exc}"],
            }

    def route_after_retrieve(state: AdGraphState) -> Literal["generate_tts", "fallback_tts"]:
        if state.get("matched_ad") is not None and llm is not None:
            return "generate_tts"
        return "fallback_tts"

    async def generate_tts(state: AdGraphState) -> AdGraphState:
        analysis = state["analysis"]
        matched_ad = state["matched_ad"]
        context = state["context"]
        assert analysis is not None and matched_ad is not None and context is not None and llm is not None

        errors = list(state.get("errors") or [])
        degraded = bool(state.get("degraded", False))
        try:
            text = await asyncio.wait_for(
                llm.generate_tts_message(analysis, matched_ad, context),
                timeout=tts_timeout_seconds,
            )
            cleaned = (text or "").strip()
            if cleaned:
                return {
                    "tts_message": cleaned,
                    "used_fallback_tts": False,
                    "degraded": degraded,
                    "errors": errors,
                }
            logger.warning("2차 TTS 멘트 생성 결과가 비어 있어 폴백 문구 사용")
            return {
                "tts_message": resolve_fallback_tts(matched_ad.ad),
                "used_fallback_tts": True,
                "degraded": True,
                "errors": [*errors, "빈 TTS 응답"],
            }
        except TimeoutError:
            logger.warning("2차 TTS 멘트 생성 타임아웃 (%.1fs) -> 폴백 사용", tts_timeout_seconds)
            return {
                "tts_message": resolve_fallback_tts(matched_ad.ad),
                "used_fallback_tts": True,
                "degraded": True,
                "errors": [*errors, "TTS 멘트 생성 타임아웃"],
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("2차 TTS 멘트 생성 실패 -> 폴백 사용: %s", exc)
            return {
                "tts_message": resolve_fallback_tts(matched_ad.ad),
                "used_fallback_tts": True,
                "degraded": True,
                "errors": [*errors, f"TTS 멘트 생성 실패: {exc}"],
            }

    async def fallback_tts(state: AdGraphState) -> AdGraphState:
        matched_ad = state.get("matched_ad")
        errors = list(state.get("errors") or [])
        degraded = bool(state.get("degraded", False))
        if matched_ad is None:
            return {
                "tts_message": resolve_fallback_tts(None),
                "used_fallback_tts": True,
                "degraded": True,
                "errors": [*errors, "매칭된 광고 없음"],
            }
        return {
            "tts_message": resolve_fallback_tts(matched_ad.ad),
            "used_fallback_tts": True,
            "degraded": degraded,
            "errors": errors,
        }

    async def finalize_recommendation(state: AdGraphState) -> AdGraphState:
        matched_ad = state.get("matched_ad")
        used_fallback_tts = bool(state.get("used_fallback_tts", False))
        degraded = bool(state.get("degraded", False))
        errors = list(state.get("errors") or [])

        status: RecommendationStatus = (
            "fallback" if (used_fallback_tts or degraded or matched_ad is None) else "completed"
        )
        recommendation = AdRecommendation(
            session_id=state["session_id"],
            car_num=state.get("car_num"),
            line_num=state.get("line_num"),
            status=status,
            context=state.get("context"),
            analysis=state.get("analysis"),
            matched_ad=matched_ad,
            candidates=list(state.get("candidates") or []),
            tts_message=state.get("tts_message", ""),
            used_fallback_tts=used_fallback_tts,
            error="; ".join(errors) if errors else None,
            created_at=state["created_at"],
            updated_at=clock(),
        )
        return {"recommendation": recommendation}

    graph = StateGraph(AdGraphState)
    graph.add_node("collect_context", collect_context)
    graph.add_node("analyze_situation", analyze_situation)
    graph.add_node("retrieve_ads", retrieve_ads)
    graph.add_node("generate_tts", generate_tts)
    graph.add_node("fallback_tts", fallback_tts)
    graph.add_node("finalize_recommendation", finalize_recommendation)

    graph.add_edge(START, "collect_context")
    graph.add_edge("collect_context", "analyze_situation")
    graph.add_edge("analyze_situation", "retrieve_ads")
    graph.add_conditional_edges(
        "retrieve_ads",
        route_after_retrieve,
        {
            "generate_tts": "generate_tts",
            "fallback_tts": "fallback_tts",
        },
    )
    graph.add_edge("generate_tts", "finalize_recommendation")
    graph.add_edge("fallback_tts", "finalize_recommendation")
    graph.add_edge("finalize_recommendation", END)

    return graph.compile()
