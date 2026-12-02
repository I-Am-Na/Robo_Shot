"""상황 인식 맞춤형 광고 추천 에이전트 러너.

파이프라인:
  1. 컨텍스트 수집 (KST 시간 + Open-Meteo 캐시/Override + 차량 bbox 크롭)
  2. 상황 분석     (gpt-4o 1차 멀티모달 상황 분석, 타임아웃/오류 시 규칙 폴백)
  3. 광고 검색     (multilingual-e5-small + ChromaDB 코사인 유사도 Top-K + 카탈로그 하이드레이션)
  4. TTS 멘트 생성 (매칭 상품 & LLM 있음 → gpt-4o 2차 멘트 생성, 실패/미매칭 시 폴백)
  5. 추천 결과 조립 (AdRecommendation 반환)
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
import logging
from typing import TYPE_CHECKING, TypedDict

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


class AdAgentInput(TypedDict, total=False):
    """광고 추천 에이전트 입력 페이로드."""

    session_id: str
    image_bytes: bytes | None
    car_num: str | None
    line_num: LineNum | None
    car_bbox: tuple[int, int, int, int] | None
    top_k: int
    created_at: datetime


def build_ad_agent_runner(
    *,
    context_service: ContextService,
    store: AdVectorStore | None,
    llm: AdRecommendationLLM | None,
    clock: Callable[[], datetime],
    catalog_service: AdCatalogService | None = None,
    analysis_timeout_seconds: float = 10.0,
    tts_timeout_seconds: float = 4.0,
) -> Callable[[AdAgentInput], Awaitable[AdRecommendation]]:
    """광고 추천 파이프라인을 비동기 에이전트 러너 함수로 빌드한다."""

    async def _collect_context(payload: AdAgentInput) -> tuple[EnvironmentContext, bytes | None]:
        context = await context_service.get_context()
        prepared_image = payload.get("image_bytes")
        car_bbox = payload.get("car_bbox")
        if prepared_image and car_bbox is not None:
            try:
                prepared_image = await asyncio.to_thread(
                    resize_image_bytes,
                    prepared_image,
                    bbox=car_bbox,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("차량 bbox 크롭 실패 (원본 프레임 유지): %s", exc)
        return context, prepared_image

    async def _analyze_situation(
        context: EnvironmentContext,
        prepared_image: bytes | None,
        line_num: LineNum | None,
        errors: list[str],
        degraded: bool,
    ) -> tuple[SituationAnalysis, bool]:
        if llm is None:
            errors.append("LLM 미설정(OPENAI_API_KEY 확인)")
            return build_fallback_analysis(context), True

        try:
            coro = (
                llm.analyze_situation(prepared_image, context, line_num=line_num)
                if line_num is not None
                else llm.analyze_situation(prepared_image, context)
            )
            analysis = await asyncio.wait_for(coro, timeout=analysis_timeout_seconds)
            return analysis, degraded
        except TimeoutError:
            logger.warning("1차 멀티모달 상황 분석 타임아웃 (%.1fs)", analysis_timeout_seconds)
            errors.append("상황 분석 타임아웃")
            return build_fallback_analysis(context), True
        except Exception as exc:  # noqa: BLE001
            logger.warning("1차 멀티모달 상황 분석 실패 (폴백 사용): %s", exc)
            errors.append(f"상황 분석 실패: {exc}")
            return build_fallback_analysis(context), True

    async def _retrieve_ads(
        analysis: SituationAnalysis,
        top_k: int,
        errors: list[str],
        degraded: bool,
    ) -> tuple[list[MatchedAd], MatchedAd | None, bool]:
        if store is None:
            errors.append("광고 벡터 저장소 미초기화")
            return [], None, True

        try:
            fetch_k = max(top_k * 3, top_k) if catalog_service is not None else top_k
            raw_matches = await asyncio.to_thread(store.search, analysis.search_query, fetch_k)
            matches = (
                await catalog_service.hydrate_matches(raw_matches, top_k=top_k)
                if catalog_service is not None
                else raw_matches
            )
            return matches, (matches[0] if matches else None), degraded
        except Exception as exc:  # noqa: BLE001
            logger.warning("ChromaDB 광고 검색 실패: %s", exc)
            errors.append(f"벡터 검색 실패: {exc}")
            return [], None, True

    async def _generate_or_fallback_tts(
        analysis: SituationAnalysis,
        matched_ad: MatchedAd | None,
        context: EnvironmentContext,
        errors: list[str],
        degraded: bool,
    ) -> tuple[str, bool, bool]:
        if matched_ad is None:
            errors.append("매칭된 광고 없음")
            return resolve_fallback_tts(None), True, True

        if llm is None:
            return resolve_fallback_tts(matched_ad.ad), True, degraded

        try:
            text = await asyncio.wait_for(
                llm.generate_tts_message(analysis, matched_ad, context),
                timeout=tts_timeout_seconds,
            )
            cleaned = (text or "").strip()
            if cleaned:
                return cleaned, False, degraded
            logger.warning("2차 TTS 멘트 생성 결과가 비어 있어 폴백 문구 사용")
            errors.append("빈 TTS 응답")
            return resolve_fallback_tts(matched_ad.ad), True, True
        except TimeoutError:
            logger.warning("2차 TTS 멘트 생성 타임아웃 (%.1fs) -> 폴백 사용", tts_timeout_seconds)
            errors.append("TTS 멘트 생성 타임아웃")
            return resolve_fallback_tts(matched_ad.ad), True, True
        except Exception as exc:  # noqa: BLE001
            logger.warning("2차 TTS 멘트 생성 실패 -> 폴백 사용: %s", exc)
            errors.append(f"TTS 멘트 생성 실패: {exc}")
            return resolve_fallback_tts(matched_ad.ad), True, True

    async def run_ad_agent(payload: AdAgentInput) -> AdRecommendation:
        errors: list[str] = []
        degraded = False

        context, prepared_image = await _collect_context(payload)
        analysis, degraded = await _analyze_situation(
            context,
            prepared_image,
            payload.get("line_num"),
            errors,
            degraded,
        )
        top_k = max(1, int(payload.get("top_k", 1)))
        candidates, matched_ad, degraded = await _retrieve_ads(
            analysis,
            top_k,
            errors,
            degraded,
        )
        tts_message, used_fallback_tts, degraded = await _generate_or_fallback_tts(
            analysis,
            matched_ad,
            context,
            errors,
            degraded,
        )

        status: RecommendationStatus = (
            "fallback" if (used_fallback_tts or degraded or matched_ad is None) else "completed"
        )
        return AdRecommendation(
            session_id=payload["session_id"],
            car_num=payload.get("car_num"),
            line_num=payload.get("line_num"),
            status=status,
            context=context,
            analysis=analysis,
            matched_ad=matched_ad,
            candidates=candidates,
            tts_message=tts_message,
            used_fallback_tts=used_fallback_tts,
            error="; ".join(errors) if errors else None,
            created_at=payload["created_at"],
            updated_at=clock(),
        )

    return run_ad_agent
