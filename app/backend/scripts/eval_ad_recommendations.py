#!/usr/bin/env python3
"""상황 인식 맞춤형 광고 추천 품질 평가 스크립트.

광고 카탈로그 JSON(--ads)과 시나리오 JSON(--scenarios)을 입력받아:
- e2e 모드: Override 컨텍스트 -> gpt-4o 1차 상황 분석 -> E5+ChromaDB 검색 -> gpt-4o 2차 TTS 생성
- retrieval 모드: E5+ChromaDB 벡터 검색만 단독 평가 (OpenAI API 호출 없음)

측정 지표:
- Hit@1, Hit@K (기대 상품 ID 적중률)
- Top-1 유사도 및 1~2위 유사도 마진(margin)
- 시나리오별·평균 지연시간(ms)
- TTS 멘트 길이(권장 15~75자), 폴백 여부, 금지어(개인정보·모형 언급) 검사

사용 예시:
  cd app/backend
  env -u PYTHONPATH .venv/bin/python scripts/eval_ad_recommendations.py --print-template
  env -u PYTHONPATH .venv/bin/python scripts/eval_ad_recommendations.py \
      --ads /path/to/ads.json --scenarios /path/to/scenarios.json --mode e2e --top-k 3
  env -u PYTHONPATH .venv/bin/python scripts/eval_ad_recommendations.py \
      --ads /path/to/ads.json --scenarios /path/to/scenarios.json --mode retrieval --top-k 3
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import sys
import tempfile
import time
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

# app/backend/scripts/ 에서 직접 실행할 때도 `src.*` 임포트가 동작하도록 경로 추가
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from src.application.ad.context_service import ContextService
from src.application.ad.ports import AdRecommendationLLM, AdVectorStore, WeatherReading
from src.application.ad.recommendation_service import AdRecommendationService
from src.core.config import settings
from src.domain.ad.value_objects import ContextOverride
from src.infrastructure.ad.chroma_store import ChromaAdStore
from src.infrastructure.ad.e5_embedder import E5Embedder
from src.infrastructure.ad.loader import upsert_ads_from_json
from src.infrastructure.ad.open_meteo import OpenMeteoWeatherClient
from src.infrastructure.ad.openai_recommender import OpenAIAdRecommender

EvalMode = Literal["e2e", "retrieval"]

PII_FORBIDDEN_TERMS: tuple[str, ...] = ("남성", "여성", "남자", "여자", "얼굴", "연령", "나이대", "중년", "청년", "번호판")
TTS_FORBIDDEN_TERMS: tuple[str, ...] = PII_FORBIDDEN_TERMS + ("모형", "장난감", "미니어처", "피규어", "토이")

MIN_TTS_CHARS = 15
MAX_TTS_CHARS = 75


class EvalScenario(BaseModel):
    """평가 시나리오 1건 스키마."""

    name: str = Field(..., min_length=1, description="시나리오 이름")
    expected_ad_ids: list[str] = Field(..., min_length=1, description="정답으로 인정할 광고 ID 목록")
    image_path: str | None = Field(default=None, description="차량 스냅샷 이미지 경로 (scenarios.json 기준 상대 경로 가능)")
    override: ContextOverride | None = Field(default=None, description="시연용 시간·날씨 Override 설정")
    query: str | None = Field(default=None, description="retrieval 모드에서 직접 검색할 쿼리")


class ScenarioEvalResult(BaseModel):
    """시나리오 1건 평가 결과."""

    name: str
    mode: EvalMode
    expected_ad_ids: list[str]
    matched_ids: list[str]
    matched_names: list[str]
    hit_at_1: bool
    hit_at_k: bool
    top1_similarity: float | None = None
    similarity_margin: float | None = None
    latency_ms: float
    status: str | None = None
    vehicle_type: str | None = None
    search_query: str | None = None
    tts_message: str | None = None
    tts_length: int | None = None
    used_fallback_tts: bool | None = None
    rule_warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class EvalSummary(BaseModel):
    """전체 평가 리포트 요약."""

    mode: EvalMode
    top_k: int
    total_scenarios: int
    hit_at_1_count: int
    hit_at_k_count: int
    hit_at_1_rate: float
    hit_at_k_rate: float
    avg_top1_similarity: float | None
    avg_latency_ms: float
    fallback_tts_count: int
    warning_count: int
    results: list[ScenarioEvalResult]


class _StaticWeatherClient:
    """retrieval/오프라인 테스트용 정적 날씨 클라이언트."""

    async def fetch(self, latitude: float, longitude: float) -> WeatherReading:
        return WeatherReading(temperature_c=20.0, weather_code=0, weather_label="맑음")


def load_scenarios(path: str | Path) -> list[EvalScenario]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "scenarios" in raw:
        raw = raw["scenarios"]
    if not isinstance(raw, list):
        raise ValueError("시나리오 JSON은 배열 또는 {'scenarios': [...]} 형식이어야 합니다.")
    return [EvalScenario.model_validate(item) for item in raw]


def check_text_rules(
    *,
    tts_message: str,
    situation_summary: str | None = None,
    vehicle_features: list[str] | None = None,
    min_chars: int = MIN_TTS_CHARS,
    max_chars: int = MAX_TTS_CHARS,
) -> list[str]:
    """TTS 길이 및 금지어(개인정보·모형 언급) 규칙 위반 항목을 반환한다."""
    warnings: list[str] = []
    text = (tts_message or "").strip()
    if not text:
        warnings.append("TTS 멘트가 비어 있음")
    else:
        length = len(text)
        if length < min_chars or length > max_chars:
            warnings.append(f"TTS 길이 권장 범위({min_chars}~{max_chars}자) 이탈: {length}자")
        found_tts = [term for term in TTS_FORBIDDEN_TERMS if term in text]
        if found_tts:
            warnings.append(f"TTS 금지어 포함: {', '.join(found_tts)}")

    analysis_blob = " ".join([situation_summary or "", *(vehicle_features or [])])
    found_pii = [term for term in PII_FORBIDDEN_TERMS if term in analysis_blob]
    if found_pii:
        warnings.append(f"상황 분석 개인정보 추정어 포함: {', '.join(found_pii)}")

    return warnings


def _resolve_image_bytes(image_path: str | None, base_dir: Path | None) -> bytes | None:
    if not image_path:
        return None
    p = Path(image_path)
    if not p.is_absolute() and base_dir is not None:
        p = base_dir / p
    return p.read_bytes()


async def evaluate_scenarios(
    scenarios: list[EvalScenario],
    *,
    store: AdVectorStore,
    mode: EvalMode = "e2e",
    top_k: int = 3,
    context_service: ContextService | None = None,
    llm: AdRecommendationLLM | None = None,
    base_dir: Path | None = None,
) -> EvalSummary:
    """주어진 시나리오 목록에 대해 추천 품질을 평가하고 요약 리포트를 반환한다."""
    if top_k < 1:
        raise ValueError(f"top_k는 1 이상이어야 합니다: {top_k}")
    if mode == "e2e" and context_service is None:
        context_service = ContextService(
            weather_client=_StaticWeatherClient(),
            clock=lambda: datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None, microsecond=0),
        )

    rec_service = (
        AdRecommendationService(
            context_service=context_service,
            store=store,
            llm=llm,
            clock=lambda: datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None, microsecond=0),
            analysis_timeout_seconds=settings.ad_analysis_timeout_seconds,
            tts_timeout_seconds=settings.ad_tts_timeout_seconds,
        )
        if mode == "e2e" and context_service is not None
        else None
    )

    results: list[ScenarioEvalResult] = []

    for idx, sc in enumerate(scenarios, start=1):
        expected_set = set(sc.expected_ad_ids)
        start = time.perf_counter()

        if mode == "retrieval":
            query = (sc.query or "").strip()
            if not query:
                raise ValueError(f"retrieval 모드에서는 시나리오 '{sc.name}'에 query 필드가 필요합니다.")
            matches = await asyncio.to_thread(store.search, query, top_k)
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

            matched_ids = [m.ad.id for m in matches]
            matched_names = [m.ad.product_name for m in matches]
            top1_sim = matches[0].similarity if matches else None
            margin = round(matches[0].similarity - matches[1].similarity, 6) if len(matches) >= 2 else None

            results.append(
                ScenarioEvalResult(
                    name=sc.name,
                    mode=mode,
                    expected_ad_ids=sc.expected_ad_ids,
                    matched_ids=matched_ids,
                    matched_names=matched_names,
                    hit_at_1=bool(matched_ids and matched_ids[0] in expected_set),
                    hit_at_k=any(mid in expected_set for mid in matched_ids),
                    top1_similarity=top1_sim,
                    similarity_margin=margin,
                    latency_ms=elapsed_ms,
                    search_query=query,
                )
            )
            continue

        assert context_service is not None and rec_service is not None
        if sc.override is not None:
            context_service.set_override(sc.override)
        else:
            context_service.clear_override()

        image_bytes = _resolve_image_bytes(sc.image_path, base_dir)
        rec = await rec_service.recommend_now(
            session_id=f"eval_{idx}",
            image_bytes=image_bytes,
            top_k=top_k,
        )
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 2)

        matches = rec.candidates
        matched_ids = [m.ad.id for m in matches]
        matched_names = [m.ad.product_name for m in matches]
        top1_sim = matches[0].similarity if matches else None
        margin = round(matches[0].similarity - matches[1].similarity, 6) if len(matches) >= 2 else None

        warnings = check_text_rules(
            tts_message=rec.tts_message,
            situation_summary=rec.analysis.situation_summary if rec.analysis else None,
            vehicle_features=rec.analysis.vehicle_features if rec.analysis else None,
        )
        if rec.used_fallback_tts:
            warnings.append("폴백 TTS 사용됨")

        results.append(
            ScenarioEvalResult(
                name=sc.name,
                mode=mode,
                expected_ad_ids=sc.expected_ad_ids,
                matched_ids=matched_ids,
                matched_names=matched_names,
                hit_at_1=bool(matched_ids and matched_ids[0] in expected_set),
                hit_at_k=any(mid in expected_set for mid in matched_ids),
                top1_similarity=top1_sim,
                similarity_margin=margin,
                latency_ms=elapsed_ms,
                status=rec.status,
                vehicle_type=rec.analysis.vehicle_type if rec.analysis else None,
                search_query=rec.analysis.search_query if rec.analysis else None,
                tts_message=rec.tts_message,
                tts_length=len(rec.tts_message),
                used_fallback_tts=rec.used_fallback_tts,
                rule_warnings=warnings,
                error=rec.error,
            )
        )

    total = len(results)
    hit1 = sum(1 for r in results if r.hit_at_1)
    hitk = sum(1 for r in results if r.hit_at_k)
    sims = [r.top1_similarity for r in results if r.top1_similarity is not None]
    avg_sim = round(sum(sims) / len(sims), 4) if sims else None
    avg_lat = round(sum(r.latency_ms for r in results) / total, 2) if total else 0.0
    fb_count = sum(1 for r in results if r.used_fallback_tts)
    warn_count = sum(len(r.rule_warnings) for r in results)

    return EvalSummary(
        mode=mode,
        top_k=top_k,
        total_scenarios=total,
        hit_at_1_count=hit1,
        hit_at_k_count=hitk,
        hit_at_1_rate=round(hit1 / total, 4) if total else 0.0,
        hit_at_k_rate=round(hitk / total, 4) if total else 0.0,
        avg_top1_similarity=avg_sim,
        avg_latency_ms=avg_lat,
        fallback_tts_count=fb_count,
        warning_count=warn_count,
        results=results,
    )


def format_summary_report(summary: EvalSummary) -> str:
    """터미널 출력용 읽기 쉬운 리포트 문자열을 생성한다."""
    lines = [
        f"=== 광고 추천 품질 평가 리포트 (mode={summary.mode}, top_k={summary.top_k}) ===",
        f"- 시나리오 수: {summary.total_scenarios}",
        f"- Hit@1: {summary.hit_at_1_count}/{summary.total_scenarios} ({summary.hit_at_1_rate * 100:.1f}%)",
        f"- Hit@{summary.top_k}: {summary.hit_at_k_count}/{summary.total_scenarios} ({summary.hit_at_k_rate * 100:.1f}%)",
        f"- 평균 Top-1 유사도: {summary.avg_top1_similarity if summary.avg_top1_similarity is not None else '-'}",
        f"- 평균 지연시간: {summary.avg_latency_ms:.1f} ms",
        f"- 폴백 TTS 사용: {summary.fallback_tts_count}건 | 규칙 경고: {summary.warning_count}건",
        "",
    ]
    for r in summary.results:
        mark = "PASS" if r.hit_at_1 else ("TOP-K" if r.hit_at_k else "MISS")
        top_name = r.matched_names[0] if r.matched_names else "-"
        top_id = r.matched_ids[0] if r.matched_ids else "-"
        sim_str = f"{r.top1_similarity:.4f}" if r.top1_similarity is not None else "-"
        margin_str = f"+{r.similarity_margin:.4f}" if r.similarity_margin is not None else "-"
        lines.append(
            f"[{mark:5}] {r.name} | Top-1: {top_id}({top_name}) sim={sim_str} margin={margin_str} | {r.latency_ms:.0f}ms"
        )
        if r.vehicle_type or r.search_query:
            lines.append(f"        차량={r.vehicle_type or '-'} | 쿼리={r.search_query or '-'}")
        if r.tts_message is not None:
            lines.append(f"        TTS({r.tts_length}자): {r.tts_message}")
        if r.rule_warnings:
            lines.append(f"        경고: {' / '.join(r.rule_warnings)}")
        if r.error:
            lines.append(f"        오류: {r.error}")
    return "\n".join(lines)


def scenario_template_json() -> str:
    """사용자가 바로 복사해 시나리오 파일을 만들 수 있는 템플릿 JSON."""
    template = [
        {
            "name": "심야 비 오는 날 경찰차",
            "image_path": "./images/police_car.jpg",
            "override": {
                "time_slot": "심야",
                "weather_label": "비",
                "temperature_c": 3.0,
                "is_weekend": False,
            },
            "query": "심야 야간 순찰 경찰차 졸음 예방 피로 회복 음료",
            "expected_ad_ids": ["ad_001"],
        }
    ]
    return json.dumps(template, ensure_ascii=False, indent=2)


async def _run_cli(args: argparse.Namespace) -> int:
    if args.print_template:
        print(scenario_template_json())
        return 0

    if not args.ads or not args.scenarios:
        raise SystemExit("--ads 와 --scenarios 파일 경로를 모두 지정해야 합니다. (템플릿 확인: --print-template)")

    scenarios_path = Path(args.scenarios)
    scenarios = load_scenarios(scenarios_path)

    embedder = E5Embedder.get_instance(args.embedding_model)
    embedder.preload()

    with tempfile.TemporaryDirectory(prefix="robo_shot_eval_") as tmp_dir:
        chroma_dir = Path(args.chroma_dir) if args.chroma_dir else Path(tmp_dir) / "chroma"
        store = ChromaAdStore(
            embedder=embedder,
            persist_dir=chroma_dir,
            collection_name=args.collection,
        )
        upserted = upsert_ads_from_json(store, args.ads)
        print(f"Loaded {upserted} ads into evaluation store (total={store.count()}).")

        context_service = None
        llm = None
        if args.mode == "e2e":
            context_service = ContextService(
                weather_client=OpenMeteoWeatherClient(timeout=settings.ad_weather_timeout_seconds),
                clock=lambda: datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None, microsecond=0),
                latitude=settings.ad_weather_latitude,
                longitude=settings.ad_weather_longitude,
                ttl_seconds=settings.ad_weather_cache_ttl_seconds,
            )
            if settings.openai_api_key:
                llm = OpenAIAdRecommender(
                    api_key=settings.openai_api_key,
                    model=args.model or settings.openai_model,
                    image_max_width=settings.ad_image_max_width,
                )
            else:
                print("경고: OPENAI_API_KEY가 없어 LLM 단계는 폴백 모드로 실행됩니다.")

        summary = await evaluate_scenarios(
            scenarios,
            store=store,
            mode=args.mode,
            top_k=args.top_k,
            context_service=context_service,
            llm=llm,
            base_dir=scenarios_path.parent,
        )

    print(format_summary_report(summary))

    if args.output:
        Path(args.output).write_text(
            summary.model_dump_json(indent=2),
            encoding="utf-8",
        )
        print(f"\n상세 리포트 저장 완료: {args.output}")

    if args.fail_under_hit1 is not None and summary.hit_at_1_rate < args.fail_under_hit1:
        print(
            f"\nFAIL: Hit@1 ({summary.hit_at_1_rate:.2%}) < 기준 ({args.fail_under_hit1:.2%})",
            file=sys.stderr,
        )
        return 1
    return 0


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("1 이상의 정수여야 합니다.") from exc
    if value < 1:
        raise argparse.ArgumentTypeError("1 이상의 정수여야 합니다.")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="상황 인식 맞춤형 광고 추천 품질 평가 CLI")
    parser.add_argument("--ads", help="광고 카탈로그 JSON 파일 경로")
    parser.add_argument("--scenarios", help="평가 시나리오 JSON 파일 경로")
    parser.add_argument("--mode", choices=("e2e", "retrieval"), default="e2e", help="평가 모드 (기본: e2e)")
    parser.add_argument("--top-k", type=_positive_int, default=3, help="상위 K건 검색 (1 이상, 기본: 3)")
    parser.add_argument("--model", default=None, help="OpenAI 모델명 오버라이드 (미지정 시 .env OPENAI_MODEL)")
    parser.add_argument("--embedding-model", default=settings.ad_embedding_model, help="임베딩 모델명")
    parser.add_argument("--chroma-dir", default=None, help="ChromaDB 디렉터리 (미지정 시 임시 격리 디렉터리 사용)")
    parser.add_argument("--collection", default="eval_ads", help="평가용 컬렉션 이름")
    parser.add_argument("--output", default=None, help="상세 JSON 리포트 저장 경로")
    parser.add_argument("--fail-under-hit1", type=float, default=None, help="Hit@1 최소 기준 (예: 0.8)")
    parser.add_argument("--print-template", action="store_true", help="시나리오 JSON 템플릿 출력 후 종료")
    args = parser.parse_args(argv)
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
