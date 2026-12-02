"""비동기·비차단 상황 인식 맞춤형 광고 추천 오케스트레이터.

1. 컨텍스트 수집 (KST 시간 + 1시간 캐시 Open-Meteo 날씨 / Override)
2. 멀티모달 상황 분석 (gpt-4o 1차 호출 → Structured Output)
3. 벡터 검색 (multilingual-e5-small + ChromaDB 코사인 유사도 Top-K)
4. 맞춤형 TTS 멘트 생성 (gpt-4o 2차 호출, 타임아웃/오류 시 fallback_tts_template)

오디오 Half-Duplex 충돌을 피하기 위해 직접 음성을 재생하지 않고 `tts_message` 텍스트만 저장·반환한다.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime
import logging

from src.application.ad.context_service import ContextService
from src.application.ad.ports import AdRecommendationLLM, AdVectorStore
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

logger = logging.getLogger(__name__)


class AdSessionStore:
    """세션 ID 및 차량 번호 기준 최신 추천 결과를 보관하는 인메모리 저장소."""

    def __init__(self, max_sessions: int = 200) -> None:
        self._max_sessions = max(1, max_sessions)
        self._sessions: OrderedDict[str, AdRecommendation] = OrderedDict()
        self._by_car: dict[str, str] = {}
        self._by_line: dict[int, str] = {}
        self._seq: int = 0
        self._session_order: dict[str, int] = {}

    def put(self, recommendation: AdRecommendation, *, bump_order: bool = False) -> None:
        sid = recommendation.session_id
        prev = self._sessions.get(sid)
        if prev is not None:
            if prev.car_num and prev.car_num != recommendation.car_num and self._by_car.get(prev.car_num) == sid:
                self._by_car.pop(prev.car_num, None)
            if (
                prev.line_num is not None
                and prev.line_num != recommendation.line_num
                and self._by_line.get(prev.line_num) == sid
            ):
                self._by_line.pop(prev.line_num, None)

        if bump_order or sid not in self._session_order:
            self._seq += 1
            self._session_order[sid] = self._seq
        my_order = self._session_order[sid]

        self._sessions[sid] = recommendation
        self._sessions.move_to_end(sid)

        if recommendation.car_num:
            existing_car_sid = self._by_car.get(recommendation.car_num)
            if existing_car_sid is None or self._session_order.get(existing_car_sid, -1) <= my_order:
                self._by_car[recommendation.car_num] = sid
        if recommendation.line_num is not None:
            existing_line_sid = self._by_line.get(recommendation.line_num)
            if existing_line_sid is None or self._session_order.get(existing_line_sid, -1) <= my_order:
                self._by_line[recommendation.line_num] = sid

        while len(self._sessions) > self._max_sessions:
            oldest_sid, oldest = self._sessions.popitem(last=False)
            self._session_order.pop(oldest_sid, None)
            if oldest.car_num and self._by_car.get(oldest.car_num) == oldest_sid:
                self._by_car.pop(oldest.car_num, None)
            if oldest.line_num is not None and self._by_line.get(oldest.line_num) == oldest_sid:
                self._by_line.pop(oldest.line_num, None)

    def get(self, session_id: str) -> AdRecommendation | None:
        return self._sessions.get(session_id)

    def get_latest_by_car(self, car_num: str) -> AdRecommendation | None:
        sid = self._by_car.get(car_num)
        if not sid:
            return None
        return self._sessions.get(sid)

    def get_latest_by_line(self, line_num: int) -> AdRecommendation | None:
        sid = self._by_line.get(line_num)
        if not sid:
            return None
        return self._sessions.get(sid)

    def list_recent(self, limit: int = 20) -> list[AdRecommendation]:
        items = list(self._sessions.values())
        items.reverse()
        return items[:limit]


class AdRecommendationService:
    """비차단 백그라운드 추천 파이프라인 및 결과 조회 서비스."""

    def __init__(
        self,
        context_service: ContextService,
        store: AdVectorStore | None,
        llm: AdRecommendationLLM | None,
        clock: Callable[[], datetime],
        sessions: AdSessionStore | None = None,
        analysis_timeout_seconds: float = 10.0,
        tts_timeout_seconds: float = 4.0,
    ) -> None:
        self._context_service = context_service
        self._store = store
        self._llm = llm
        self._clock = clock
        self._sessions = sessions or AdSessionStore()
        self._analysis_timeout = analysis_timeout_seconds
        self._tts_timeout = tts_timeout_seconds
        self._tasks: dict[str, asyncio.Task[AdRecommendation]] = {}

    def trigger(
        self,
        session_id: str,
        image_bytes: bytes | None = None,
        car_num: str | None = None,
        line_num: LineNum | None = None,
        car_bbox: tuple[int, int, int, int] | None = None,
        top_k: int = 1,
    ) -> AdRecommendation:
        """백그라운드 비동기 태스크로 추천 분석을 즉시 시작하고 진행 중 상태를 반환한다(Non-blocking)."""
        now = self._clock()
        initial = AdRecommendation(
            session_id=session_id,
            car_num=car_num,
            line_num=line_num,
            status="running",
            tts_message="",
            used_fallback_tts=False,
            created_at=now,
            updated_at=now,
        )
        self._sessions.put(initial, bump_order=True)

        prev_task = self._tasks.pop(session_id, None)
        if prev_task is not None and not prev_task.done():
            prev_task.cancel()

        task = asyncio.create_task(
            self._run_pipeline(
                session_id=session_id,
                image_bytes=image_bytes,
                car_num=car_num,
                line_num=line_num,
                car_bbox=car_bbox,
                top_k=top_k,
                created_at=now,
            )
        )
        self._tasks[session_id] = task
        task.add_done_callback(lambda t, sid=session_id: self._on_task_done(sid, t))
        return initial

    async def recommend_now(
        self,
        session_id: str,
        image_bytes: bytes | None = None,
        car_num: str | None = None,
        line_num: LineNum | None = None,
        car_bbox: tuple[int, int, int, int] | None = None,
        top_k: int = 1,
    ) -> AdRecommendation:
        """추천 파이프라인을 직접 await하여 완료 결과를 반환한다."""
        now = self._clock()
        return await self._run_pipeline(
            session_id=session_id,
            image_bytes=image_bytes,
            car_num=car_num,
            line_num=line_num,
            car_bbox=car_bbox,
            top_k=top_k,
            created_at=now,
        )

    async def wait_for_session(self, session_id: str, timeout: float | None = None) -> AdRecommendation | None:
        """진행 중인 백그라운드 분석 태스크가 있으면 완료까지 대기한 뒤 결과를 반환한다."""
        task = self._tasks.get(session_id)
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except (TimeoutError, asyncio.CancelledError):
                pass
            except Exception:  # noqa: BLE001
                logger.warning("광고 분석 태스크 대기 중 예외 발생 session_id=%s", session_id)
        return self._sessions.get(session_id)

    def get_result(self, session_id: str) -> AdRecommendation | None:
        return self._sessions.get(session_id)

    def get_latest_by_car(self, car_num: str) -> AdRecommendation | None:
        return self._sessions.get_latest_by_car(car_num)

    def get_latest_by_line(self, line_num: int) -> AdRecommendation | None:
        return self._sessions.get_latest_by_line(line_num)

    async def shutdown(self) -> None:
        """서버 종료 시 남아 있는 백그라운드 태스크를 안전하게 정리한다."""
        tasks = list(self._tasks.values())
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()

    def _on_task_done(self, session_id: str, task: asyncio.Task[AdRecommendation]) -> None:
        if self._tasks.get(session_id) is task:
            self._tasks.pop(session_id, None)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning("광고 백그라운드 태스크 비정상 종료 session_id=%s: %s", session_id, exc)

    async def _run_pipeline(
        self,
        *,
        session_id: str,
        image_bytes: bytes | None,
        car_num: str | None,
        line_num: LineNum | None,
        car_bbox: tuple[int, int, int, int] | None,
        top_k: int,
        created_at: datetime,
    ) -> AdRecommendation:
        errors: list[str] = []
        degraded = False
        context: EnvironmentContext | None = None
        analysis: SituationAnalysis | None = None
        candidates: list[MatchedAd] = []
        matched_ad: MatchedAd | None = None
        tts_message = ""
        used_fallback_tts = False
        status: RecommendationStatus = "completed"

        try:
            # 1. 컨텍스트 수집 (KST 시간 + Open-Meteo 1시간 캐시 / Override)
            context = await self._context_service.get_context()

            # 선택: 전체 관제 프레임 + 차량 bbox가 함께 오면 대상 차량만 크롭해 2대 동시 진입 혼동을 차단한다
            prepared_image = image_bytes
            if prepared_image and car_bbox is not None:
                try:
                    prepared_image = await asyncio.to_thread(
                        resize_image_bytes,
                        prepared_image,
                        bbox=car_bbox,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("차량 bbox 크롭 실패 (원본 프레임 유지): %s", exc)

            # 2. 멀티모달 상황 분석 (gpt-4o 1차 호출)
            analysis, analysis_err = await self._step_analyze_situation(
                prepared_image,
                context,
                line_num=line_num,
            )
            if analysis_err is not None:
                degraded = True
                errors.append(analysis_err)

            # 3. 벡터 검색 (multilingual-e5-small + ChromaDB 코사인 유사도)
            candidates, search_err = await self._step_vector_search(analysis.search_query, top_k)
            if search_err is not None:
                degraded = True
                errors.append(search_err)
            matched_ad = candidates[0] if candidates else None

            # 4. 맞춤형 TTS 멘트 생성 (gpt-4o 2차 호출 + 타임아웃/오류 폴백)
            tts_message, used_fallback_tts, tts_err = await self._step_generate_tts(
                analysis=analysis,
                matched_ad=matched_ad,
                context=context,
            )
            if tts_err is not None:
                degraded = True
                errors.append(tts_err)

            if used_fallback_tts or degraded or matched_ad is None:
                status = "fallback"
            else:
                status = "completed"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 어떤 예외도 주유/결제/로봇 제어를 막지 않는다
            logger.exception("광고 추천 파이프라인 예기치 않은 오류 session_id=%s", session_id)
            errors.append(f"pipeline: {exc}")
            tts_message = resolve_fallback_tts(matched_ad.ad if matched_ad else None)
            used_fallback_tts = True
            status = "fallback"

        result = AdRecommendation(
            session_id=session_id,
            car_num=car_num,
            line_num=line_num,
            status=status,
            context=context,
            analysis=analysis,
            matched_ad=matched_ad,
            candidates=candidates,
            tts_message=tts_message,
            used_fallback_tts=used_fallback_tts,
            error="; ".join(errors) if errors else None,
            created_at=created_at,
            updated_at=self._clock(),
        )
        self._sessions.put(result)
        return result

    async def _step_analyze_situation(
        self,
        image_bytes: bytes | None,
        context: EnvironmentContext,
        line_num: int | None = None,
    ) -> tuple[SituationAnalysis, str | None]:
        if self._llm is None:
            return build_fallback_analysis(context), "LLM 미설정(OPENAI_API_KEY 확인)"
        try:
            coro = (
                self._llm.analyze_situation(image_bytes, context, line_num=line_num)
                if line_num is not None
                else self._llm.analyze_situation(image_bytes, context)
            )
            analysis = await asyncio.wait_for(coro, timeout=self._analysis_timeout)
            return analysis, None
        except TimeoutError:
            logger.warning("1차 멀티모달 상황 분석 타임아웃 (%.1fs)", self._analysis_timeout)
            return build_fallback_analysis(context), "상황 분석 타임아웃"
        except Exception as exc:  # noqa: BLE001
            logger.warning("1차 멀티모달 상황 분석 실패 (폴백 사용): %s", exc)
            return build_fallback_analysis(context), f"상황 분석 실패: {exc}"

    async def _step_vector_search(
        self,
        search_query: str,
        top_k: int,
    ) -> tuple[list[MatchedAd], str | None]:
        if self._store is None:
            return [], "광고 벡터 저장소 미초기화"
        try:
            matches = await asyncio.to_thread(self._store.search, search_query, max(1, top_k))
            return matches, None
        except Exception as exc:  # noqa: BLE001
            logger.warning("ChromaDB 광고 검색 실패: %s", exc)
            return [], f"벡터 검색 실패: {exc}"

    async def _step_generate_tts(
        self,
        *,
        analysis: SituationAnalysis,
        matched_ad: MatchedAd | None,
        context: EnvironmentContext,
    ) -> tuple[str, bool, str | None]:
        if matched_ad is None:
            return resolve_fallback_tts(None), True, "매칭된 광고 없음"
        if self._llm is None:
            return resolve_fallback_tts(matched_ad.ad), True, None

        try:
            text = await asyncio.wait_for(
                self._llm.generate_tts_message(analysis, matched_ad, context),
                timeout=self._tts_timeout,
            )
            cleaned = (text or "").strip()
            if cleaned:
                return cleaned, False, None
            logger.warning("2차 TTS 멘트 생성 결과가 비어 있어 폴백 문구 사용")
            return resolve_fallback_tts(matched_ad.ad), True, "빈 TTS 응답"
        except TimeoutError:
            logger.warning("2차 TTS 멘트 생성 타임아웃 (%.1fs) -> 폴백 사용", self._tts_timeout)
            return resolve_fallback_tts(matched_ad.ad), True, "TTS 멘트 생성 타임아웃"
        except Exception as exc:  # noqa: BLE001
            logger.warning("2차 TTS 멘트 생성 실패 -> 폴백 사용: %s", exc)
            return resolve_fallback_tts(matched_ad.ad), True, f"TTS 멘트 생성 실패: {exc}"
