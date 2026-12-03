"""상황 인식 맞춤형 광고 추천 기능 단위 및 API 통합 테스트.

네트워크·외부 API 키·HuggingFace 모델 다운로드 없이 오프라인에서 빠르게 검증한다:
- KST 시간대 분류, 날씨 1시간 캐시 히트 / TTL 만료 갱신 / Stale-if-Error 폴백 / Override 전환·해제
- E5 'passage:'/'query:' 접두어 강제 및 ChromaDB 멱등성 upsert·코사인 유사도 검색
- gpt-4o 이미지 리사이즈(<=640px) + detail='low' + 실패·타임아웃 시 폴백 멘트 및 비차단 동작
- FastAPI /ads/* 라우터 통합 검증
"""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta
from io import BytesIO
import json
from types import SimpleNamespace

from fastapi import FastAPI
import httpx
from PIL import Image
import pytest

from src.application.ad.context_service import ContextService
from src.application.ad.ports import AdLLMError, WeatherClientError, WeatherReading
from src.application.ad.recommendation_service import AdRecommendationService, AdSessionStore
from src.domain.ad.context_rules import DEFAULT_FALLBACK_TTS, classify_time_slot, map_wmo_weather_code
from src.domain.ad.value_objects import AdItem, ContextOverride, EnvironmentContext, MatchedAd, SituationAnalysis
from src.infrastructure.ad.chroma_store import ChromaAdStore
from src.infrastructure.ad.e5_embedder import E5Embedder
from src.infrastructure.ad.image_utils import prepare_image_data_url, resize_image_bytes
from src.infrastructure.ad.loader import upsert_ads_from_json
from src.infrastructure.ad.open_meteo import parse_open_meteo_response
from src.infrastructure.ad.openai_recommender import OpenAIAdRecommender
from src.presentation.api.v1.routers import ad as ad_router


class FakeClock:
    def __init__(self, initial: datetime | None = None) -> None:
        self.now = initial or datetime(2026, 12, 1, 23, 15, 0)  # 화요일 밤

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


class FakeWeatherClient:
    def __init__(self, *results: WeatherReading | Exception, delay_seconds: float = 0.0) -> None:
        self.results = list(results)
        self.calls = 0
        self.delay_seconds = delay_seconds

    async def fetch(self, latitude: float, longitude: float) -> WeatherReading:
        self.calls += 1
        if self.delay_seconds > 0:
            await asyncio.sleep(self.delay_seconds)
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class DeterministicEmbedder:
    """키워드 기반 단위 벡터를 생성하는 테스트용 결정론적 임베더.

    E5Embedder의 실제 접두어 동작은 별도 테스트로 검증하고,
    ChromaDB 저장소 테스트에서는 실제 PersistentClient의 코사인 거리 계산을 검증한다.
    """

    def __init__(self) -> None:
        self.passage_inputs: list[str] = []
        self.query_inputs: list[str] = []

    def preload(self) -> None:
        return None

    @staticmethod
    def _vectorize(text: str) -> list[float]:
        # 4차원 정규화 벡터: [야간/피로, 한파/보온, 비/우천, 여름/시원]
        dims = [
            float(any(k in text for k in ("심야", "야간", "경찰차", "피로", "박카스", "졸음"))),
            float(any(k in text for k in ("추위", "한파", "핫팩", "따뜻", "겨울", "영하"))),
            float(any(k in text for k in ("비", "우산", "장마", "발수", "와이퍼"))),
            float(any(k in text for k in ("더위", "폭염", "시원", "아이스", "얼음"))),
        ]
        if sum(dims) == 0:
            dims[0] = 1.0
        norm = sum(v * v for v in dims) ** 0.5
        return [v / norm for v in dims]

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        self.passage_inputs.extend(texts)
        return [self._vectorize(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        self.query_inputs.append(text)
        return self._vectorize(text)


def _sample_ad(
    ad_id: str = "ad_001",
    *,
    product_name: str = "박카스 D",
    search_document: str = "박카스 D 피로회복제. 심야 운전, 야간 순찰 경찰차, 교대 근무 중 졸음 예방과 피로 회복용 에너지 음료.",
    fallback_tts_template: str = "늦은 시간까지 고생 많으십니다. 피로를 풀 수 있는 박카스 한 잔 어떠세요?",
) -> AdItem:
    return AdItem(
        id=ad_id,
        search_document=search_document,
        product_name=product_name,
        category="피로회복제",
        price=1000,
        image_url="/static/ads/images/bacchus.png",
        video_url="/static/ads/videos/bacchus.mp4",
        ad_copy_hint="늦은 밤 운행 피로 해소와 활력 충전",
        fallback_tts_template=fallback_tts_template,
    )


def _make_png_bytes(width: int, height: int, color: tuple[int, int, int] = (20, 40, 120)) -> bytes:
    img = Image.new("RGB", (width, height), color=color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. 시간·날씨 메타데이터 & 1시간 캐싱 & Stale-if-Error & Override
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (0, "심야"),
        (3, "심야"),
        (4, "새벽"),
        (6, "새벽"),
        (7, "오전"),
        (11, "오전"),
        (12, "오후"),
        (17, "오후"),
        (18, "저녁"),
        (20, "저녁"),
        (21, "밤"),
        (23, "밤"),
    ],
)
def test_kst_time_slot_classification(hour: int, expected: str):
    assert classify_time_slot(hour) == expected


def test_parse_open_meteo_response_and_wmo_mapping():
    reading = parse_open_meteo_response({"current": {"temperature_2m": 3.4, "weather_code": 63}})
    assert reading.temperature_c == 3.4
    assert reading.weather_code == 63
    assert reading.weather_label == "비"
    assert map_wmo_weather_code(73) == "눈"

    with pytest.raises(WeatherClientError):
        parse_open_meteo_response({"current": {"temperature_2m": 3.4}})


@pytest.mark.asyncio
async def test_weather_1hour_cache_hit_lock_and_ttl_refresh():
    clock = FakeClock(datetime(2026, 12, 1, 14, 0, 0))  # 화요일 오후
    client = FakeWeatherClient(
        WeatherReading(temperature_c=8.5, weather_code=0, weather_label="맑음"),
        WeatherReading(temperature_c=4.0, weather_code=61, weather_label="약한 비"),
        delay_seconds=0.02,
    )
    svc = ContextService(client, clock=clock, ttl_seconds=3600)

    # 동시 요청 5건이 들어와도 asyncio.Lock으로 외부 API는 1번만 호출
    results = await asyncio.gather(*(svc.get_context() for _ in range(5)))
    assert client.calls == 1
    assert all(r.weather_label == "맑음" and r.temperature_c == 8.5 and not r.weather_stale for r in results)
    assert results[0].day_of_week == "화요일"
    assert results[0].is_weekend is False
    assert results[0].time_slot == "오후"

    # 59분 59초 경과 → 캐시 히트
    clock.advance(seconds=3599)
    cached_ctx = await svc.get_context()
    assert client.calls == 1
    assert cached_ctx.temperature_c == 8.5

    # 3,600초(1시간) 만료 → 새 날씨 갱신
    clock.advance(seconds=1)
    refreshed_ctx = await svc.get_context()
    assert client.calls == 2
    assert refreshed_ctx.temperature_c == 4.0
    assert refreshed_ctx.weather_label == "약한 비"
    assert refreshed_ctx.weather_stale is False


@pytest.mark.asyncio
async def test_weather_stale_if_error_and_cold_start_fallback():
    clock = FakeClock(datetime(2026, 12, 5, 2, 30, 0))  # 토요일 심야

    # 콜드 스타트 실패 시 안전한 기본값 반환
    cold_svc = ContextService(
        FakeWeatherClient(WeatherClientError("timeout")),
        clock=clock,
        ttl_seconds=3600,
        default_temperature_c=18.0,
        default_weather_label="맑음",
    )
    cold_ctx = await cold_svc.get_context()
    assert cold_ctx.weather_stale is True
    assert cold_ctx.weather_source == "default"
    assert cold_ctx.temperature_c == 18.0
    assert cold_ctx.is_weekend is True
    assert cold_ctx.time_slot == "심야"

    # TTL 만료 후 타임아웃 시 직전 유효 캐시 유지 (Stale-if-Error)
    client = FakeWeatherClient(
        WeatherReading(temperature_c=-2.5, weather_code=73, weather_label="눈"),
        TimeoutError("open-meteo timed out"),
    )
    svc = ContextService(client, clock=clock, ttl_seconds=3600)
    first = await svc.get_context()
    assert (first.temperature_c, first.weather_label, first.weather_stale) == (-2.5, "눈", False)

    clock.advance(seconds=3601)
    stale = await svc.get_context()
    assert stale.temperature_c == -2.5
    assert stale.weather_label == "눈"
    assert stale.weather_stale is True
    assert stale.weather_source == "stale-cache"


@pytest.mark.asyncio
async def test_context_override_enable_and_clear():
    clock = FakeClock(datetime(2026, 12, 1, 14, 0, 0))
    client = FakeWeatherClient(WeatherReading(temperature_c=12.0, weather_code=0, weather_label="맑음"))
    svc = ContextService(client, clock=clock, ttl_seconds=3600)

    live_ctx = await svc.get_context()
    assert live_ctx.mode == "live"
    assert live_ctx.time_slot == "오후"

    # 시연용 Override 전환
    override_ctx = svc.set_override(
        ContextOverride(
            time_slot="심야",
            weather_label="폭우",
            temperature_c=2.0,
            is_weekend=True,
            day_of_week="토요일",
        )
    )
    assert svc.mode == "override"
    assert override_ctx.mode == "override"
    assert override_ctx.time_slot == "심야"
    assert override_ctx.hour == 2
    assert override_ctx.weather_label == "폭우"
    assert override_ctx.temperature_c == 2.0
    assert override_ctx.is_weekend is True
    assert override_ctx.day_of_week == "토요일"
    assert (await svc.get_context()).mode == "override"

    # Override 해제 후 live 모드 복귀
    svc.clear_override()
    assert svc.mode == "live"
    restored = await svc.get_context()
    assert restored.mode == "live"
    assert restored.time_slot == "오후"
    assert restored.weather_label == "맑음"


# ---------------------------------------------------------------------------
# 2. E5 'passage:'/'query:' 접두어 & ChromaDB 멱등성 upsert & 코사인 검색
# ---------------------------------------------------------------------------


def test_e5_embedder_enforces_prefixes_normalize_and_singleton():
    E5Embedder.reset_instances()
    load_calls: list[str] = []
    encode_calls: list[tuple[list[str], bool]] = []

    class FakeSentenceTransformer:
        def __init__(self, name: str) -> None:
            load_calls.append(name)

        def encode(self, texts: list[str], normalize_embeddings: bool = False):
            encode_calls.append((list(texts), normalize_embeddings))
            return [[0.6, 0.8] for _ in texts]

    embedder = E5Embedder(
        model_name="intfloat/multilingual-e5-small",
        model_factory=FakeSentenceTransformer,
    )
    embedder.preload()
    embedder.preload()  # 1회만 로딩되어야 함
    assert len(load_calls) == 1

    p_vecs = embedder.embed_passages(["박카스 D 피로회복제", "passage: 이미 접두어 있음"])
    q_vec = embedder.embed_query("심야 순찰 경찰차 피로 회복 음료")

    assert len(p_vecs) == 2
    assert q_vec == [0.6, 0.8]
    assert encode_calls[0] == (["passage: 박카스 D 피로회복제", "passage: 이미 접두어 있음"], True)
    assert encode_calls[1] == (["query: 심야 순찰 경찰차 피로 회복 음료"], True)

    # 싱글톤 동일 인스턴스 확인
    s1 = E5Embedder.get_instance("intfloat/multilingual-e5-small")
    s2 = E5Embedder.get_instance("intfloat/multilingual-e5-small")
    assert s1 is s2
    E5Embedder.reset_instances()


def test_ad_item_metadata_handles_none_with_primitive_types():
    ad = AdItem.model_validate(
        {
            "id": "ad_null_test",
            "search_document": "테스트 상품",
            "product_name": "테스트 상품",
            "category": None,
            "price": None,
            "image_url": None,
            "video_url": None,
            "ad_copy_hint": None,
            "fallback_tts_template": None,
        }
    )
    meta = ad.to_chroma_metadata()
    assert meta == {
        "product_name": "테스트 상품",
        "category": "",
        "price": 0,
        "image_url": "",
        "video_url": "",
        "ad_copy_hint": "",
        "fallback_tts_template": "",
    }
    assert all(isinstance(v, (str, int, float, bool)) for v in meta.values())


def test_chroma_idempotent_upsert_json_loader_and_cosine_search(tmp_path):
    embedder = DeterministicEmbedder()
    store = ChromaAdStore(
        embedder=embedder,
        persist_dir=tmp_path / "chroma_db",
        collection_name="test_ads",
    )

    # 빈 컬렉션 검색은 예외 없이 빈 리스트 반환
    assert store.search("심야 경찰차 피로", top_k=1) == []

    # 외부 JSON 파일에서 적재 + 중복 id 재적재(멱등성 검증)
    catalog_path = tmp_path / "ads.json"
    catalog_path.write_text(
        json.dumps(
            [
                _sample_ad("ad_001").model_dump(),
                {
                    "id": "ad_002",
                    "search_document": "따뜻한 핫팩 손난로. 추위 한파 겨울 영하 날씨 운전자용 보온 용품.",
                    "product_name": "하루 온팩",
                    "category": "계절용품",
                    "price": 1500,
                    "image_url": "/static/ads/images/hotpack.png",
                    "video_url": None,
                    "ad_copy_hint": "추운 겨울 손끝까지 따뜻하게",
                    "fallback_tts_template": "날씨가 많이 춥습니다. 따뜻한 핫팩 하나 챙겨가세요.",
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    inserted = upsert_ads_from_json(store, catalog_path)
    assert inserted == 2
    assert store.count() == 2

    # 동일 ID(ad_001) 수정 후 다시 upsert → 총 개수(2)는 그대로 유지되고 내용은 갱신됨
    updated_ad_001 = _sample_ad("ad_001", product_name="박카스 D (리뉴얼)")
    store.upsert_ads([updated_ad_001])
    assert store.count() == 2

    # hnsw:space == cosine 확인
    col = store._ensure_collection()
    assert (col.metadata or {}).get("hnsw:space") == "cosine"

    # 코사인 유사도 검색 Top-1 검증
    matches = store.search("심야 야간 순찰 경찰차 졸음 피로 회복", top_k=1)
    assert len(matches) == 1
    assert matches[0].ad.id == "ad_001"
    assert matches[0].ad.product_name == "박카스 D (리뉴얼)"
    assert matches[0].similarity > 0.99
    assert matches[0].ad.image_url == "/static/ads/images/bacchus.png"

    cold_matches = store.search("겨울 한파 추위 따뜻한 보온", top_k=1)
    assert cold_matches[0].ad.id == "ad_002"
    assert cold_matches[0].ad.video_url == ""


# ---------------------------------------------------------------------------
# 3. gpt-4o 이미지 리사이즈 · Structured Output · 타임아웃/오류 폴백 · 비차단
# ---------------------------------------------------------------------------


def test_image_resize_limits_width_to_640_and_preserves_small_images():
    large_png = _make_png_bytes(1280, 720)
    resized_bytes = resize_image_bytes(large_png, max_width=640)
    with Image.open(BytesIO(resized_bytes)) as out_img:
        assert out_img.width == 640
        assert out_img.height == 360
        assert out_img.format == "JPEG"

    small_png = _make_png_bytes(320, 200)
    small_url = prepare_image_data_url(small_png, max_width=640)
    assert small_url.startswith("data:image/jpeg;base64,")
    decoded = base64.b64decode(small_url.split(",", 1)[1])
    with Image.open(BytesIO(decoded)) as small_out:
        assert small_out.width == 320
        assert small_out.height == 200


@pytest.mark.asyncio
async def test_openai_recommender_uses_env_model_low_detail_and_prompts():
    recorded_parse_kwargs: list[dict] = []
    recorded_create_kwargs: list[dict] = []

    class FakeCompletions:
        async def parse(self, **kwargs):
            recorded_parse_kwargs.append(kwargs)
            analysis = SituationAnalysis(
                vehicle_type="경찰차",
                vehicle_features=["흰색 차체", "파란색·빨간색 경광등"],
                situation_summary="심야 시간대 비 오는 날 순찰 중인 경찰차입니다.",
                search_query="심야 야간 순찰 경찰차 졸음 예방 피로 회복 음료",
            )
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=analysis))])

        async def create(self, **kwargs):
            recorded_create_kwargs.append(kwargs)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="늦은 밤 순찰 고생 많으세요. 박카스 한 병으로 활력 채우세요!"))]
            )

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions()))
    recommender = OpenAIAdRecommender(api_key="test-key", model="gpt-4o-custom-env", client=fake_client)

    ctx = EnvironmentContext(
        mode="live",
        date="2026-12-01",
        day_of_week="화요일",
        is_weekend=False,
        hour=23,
        time_slot="심야",
        temperature_c=4.0,
        weather_code=61,
        weather_label="약한 비",
    )

    analysis = await recommender.analyze_situation(_make_png_bytes(1024, 768), ctx, line_num=1)
    assert analysis.vehicle_type == "경찰차"
    assert recorded_parse_kwargs[0]["model"] == "gpt-4o-custom-env"
    assert recorded_parse_kwargs[0]["response_format"] is SituationAnalysis

    user_blocks = recorded_parse_kwargs[0]["messages"][1]["content"]
    assert "1번 라인" in user_blocks[0]["text"]
    image_block = [b for b in user_blocks if b["type"] == "image_url"][0]
    assert image_block["image_url"]["detail"] == "low"

    system_prompt = recorded_parse_kwargs[0]["messages"][0]["content"]
    assert "모형" in system_prompt and "개인정보" in system_prompt

    matched = MatchedAd(ad=_sample_ad(), similarity=0.95, distance=0.05)
    tts_text = await recommender.generate_tts_message(analysis, matched, ctx)
    assert "박카스" in tts_text
    assert recorded_create_kwargs[0]["model"] == "gpt-4o-custom-env"


@pytest.mark.asyncio
async def test_recommendation_pipeline_fallbacks_and_non_blocking(tmp_path):
    clock = FakeClock(datetime(2026, 12, 1, 2, 0, 0))
    ctx_svc = ContextService(
        FakeWeatherClient(WeatherReading(temperature_c=3.0, weather_code=0, weather_label="맑음")),
        clock=clock,
    )
    store = ChromaAdStore(DeterministicEmbedder(), persist_dir=tmp_path / "ads")
    store.upsert_ads([_sample_ad("ad_001")])

    # Case 1: 2차 TTS 호출 오류 -> fallback_tts_template 반환 & 예외 없음
    class ErrorOnTtsLLM:
        async def analyze_situation(self, image_bytes, context):
            return SituationAnalysis(
                vehicle_type="경찰차",
                vehicle_features=["경광등"],
                situation_summary="심야 순찰 경찰차",
                search_query="심야 경찰차 피로 회복",
            )

        async def generate_tts_message(self, analysis, matched_ad, context):
            raise AdLLMError("OpenAI rate limit")

    svc_err = AdRecommendationService(ctx_svc, store, ErrorOnTtsLLM(), clock=clock)
    rec_err = await svc_err.recommend_now("sess_err", image_bytes=_make_png_bytes(400, 300), car_num="11가1111")
    assert rec_err.status == "fallback"
    assert rec_err.used_fallback_tts is True
    assert rec_err.matched_ad is not None
    assert rec_err.tts_message == _sample_ad().fallback_tts_template

    # Case 2: 2차 TTS 호출 타임아웃 -> fallback_tts_template 반환 & 예외 없음
    class SlowTtsLLM(ErrorOnTtsLLM):
        async def generate_tts_message(self, analysis, matched_ad, context):
            await asyncio.sleep(0.3)
            return "늦게 도착한 멘트"

    svc_timeout = AdRecommendationService(ctx_svc, store, SlowTtsLLM(), clock=clock, tts_timeout_seconds=0.05)
    rec_to = await svc_timeout.recommend_now("sess_to", car_num="22나2222")
    assert rec_to.status == "fallback"
    assert rec_to.used_fallback_tts is True
    assert rec_to.tts_message == _sample_ad().fallback_tts_template

    # Case 3: 1차 호출 실패 + 제품 폴백 템플릿 비어있음 -> 기본 안전 문구 반환
    store.upsert_ads([_sample_ad("ad_empty_tpl", fallback_tts_template="")])

    class FailingBothLLM:
        async def analyze_situation(self, image_bytes, context):
            raise RuntimeError("vision error")

        async def generate_tts_message(self, analysis, matched_ad, context):
            raise TimeoutError("tts error")

    svc_both = AdRecommendationService(ctx_svc, store, FailingBothLLM(), clock=clock)
    rec_both = await svc_both.recommend_now("sess_both", car_num="33다3333")
    assert rec_both.status == "fallback"
    assert rec_both.used_fallback_tts is True
    assert rec_both.tts_message  # 제품명 기반 또는 DEFAULT_FALLBACK_TTS 비어있지 않음

    # Case 4: 비동기·비차단 trigger -> 즉시 running 반환 후 백그라운드 완료
    class SlowHappyLLM:
        async def analyze_situation(self, image_bytes, context):
            await asyncio.sleep(0.05)
            return SituationAnalysis(
                vehicle_type="경찰차",
                vehicle_features=["경광등"],
                situation_summary="심야 순찰 경찰차",
                search_query="심야 경찰차 피로 회복",
            )

        async def generate_tts_message(self, analysis, matched_ad, context):
            await asyncio.sleep(0.02)
            return "야간 순찰 힘내세요! 박카스로 피로를 풀어보세요."

    sessions = AdSessionStore()
    svc_bg = AdRecommendationService(ctx_svc, store, SlowHappyLLM(), clock=clock, sessions=sessions)
    initial = svc_bg.trigger("sess_bg", image_bytes=_make_png_bytes(800, 600), car_num="99하9999")
    assert initial.status == "running"  # 블로킹 없이 즉시 반환

    completed = await svc_bg.wait_for_session("sess_bg", timeout=2.0)
    assert completed is not None
    assert completed.status == "completed"
    assert completed.used_fallback_tts is False
    assert completed.tts_message == "야간 순찰 힘내세요! 박카스로 피로를 풀어보세요."
    assert svc_bg.get_latest_by_car("99하9999") is completed

    # Case 5: 광고가 하나도 없어도 절대 예외 없이 기본 안내 문구 반환
    empty_store = ChromaAdStore(DeterministicEmbedder(), persist_dir=tmp_path / "empty_ads")
    svc_empty = AdRecommendationService(ctx_svc, empty_store, FailingBothLLM(), clock=clock)
    rec_empty = await svc_empty.recommend_now("sess_empty")
    assert rec_empty.tts_message == DEFAULT_FALLBACK_TTS


# ---------------------------------------------------------------------------
# 4. FastAPI /ads/* 라우터 통합 검증
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ad_fastapi_router_endpoints(tmp_path):
    from contextlib import asynccontextmanager
    from src.application.ad.catalog_service import AdCatalogService
    from src.core.dependencies import (
        get_ad_catalog_service,
        get_ad_context_service,
        get_ad_recommendation_service,
        get_ad_store,
    )

    clock = FakeClock(datetime(2026, 12, 1, 22, 0, 0))
    ctx_svc = ContextService(
        FakeWeatherClient(WeatherReading(temperature_c=5.0, weather_code=3, weather_label="흐림")),
        clock=clock,
    )
    store = ChromaAdStore(DeterministicEmbedder(), persist_dir=tmp_path / "api_ads")

    class _MemRepo:
        def __init__(self):
            self._rows: dict[str, AdItem] = {}

        async def list_all(self, *, active_only: bool = True):
            return list(self._rows.values())

        async def get_active_by_ids(self, ad_ids: list[str]):
            return {i: self._rows[i] for i in ad_ids if i in self._rows}

        async def upsert_many(self, items: list[AdItem], *, updated_at: datetime):
            for item in items:
                self._rows[item.id] = item
            return len(items)

        async def set_active(self, ad_id: str, is_active: bool, *, updated_at: datetime):
            return ad_id in self._rows

        async def count(self, *, active_only: bool = False):
            return len(self._rows)

    class _MemUoW:
        def __init__(self, repo):
            self.ad_products = repo

        async def commit(self):
            pass

        async def rollback(self):
            pass

    mem_repo = _MemRepo()

    @asynccontextmanager
    async def uow_factory():
        yield _MemUoW(mem_repo)

    catalog_svc = AdCatalogService(uow_factory=uow_factory, store=store, clock=clock, seed_path=None)

    class FakeLLM:
        async def analyze_situation(self, image_bytes, context):
            return SituationAnalysis(
                vehicle_type="경찰차",
                vehicle_features=["경광등"],
                situation_summary="밤 시간대 순찰 중인 경찰차",
                search_query="심야 경찰차 졸음 피로 회복",
            )

        async def generate_tts_message(self, analysis, matched_ad, context):
            return "밤늦게 고생 많으십니다. 박카스 D로 잠깐 활력 충전하세요!"

    rec_svc = AdRecommendationService(ctx_svc, store, FakeLLM(), clock=clock)

    test_app = FastAPI()
    test_app.include_router(ad_router.router)
    test_app.dependency_overrides[get_ad_context_service] = lambda: ctx_svc
    test_app.dependency_overrides[get_ad_store] = lambda: store
    test_app.dependency_overrides[get_ad_catalog_service] = lambda: catalog_svc
    test_app.dependency_overrides[get_ad_recommendation_service] = lambda: rec_svc

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1) 카탈로그 upsert & 조회 & 검색
        r_up = await client.post("/ads/catalog/upsert", json={"items": [_sample_ad("ad_001").model_dump()]})
        assert r_up.status_code == 200
        assert r_up.json()["upserted_count"] == 1
        assert r_up.json()["total_count"] == 1

        r_list = await client.get("/ads/catalog")
        assert r_list.status_code == 200
        assert len(r_list.json()["items"]) == 1

        r_search = await client.get("/ads/catalog/search", params={"q": "심야 경찰차 피로", "top_k": 1})
        assert r_search.status_code == 200
        assert r_search.json()["matches"][0]["ad"]["id"] == "ad_001"

        # 2) 시연용 Override 전환 및 해제
        r_ctx = await client.get("/ads/context")
        assert r_ctx.status_code == 200
        assert r_ctx.json()["context"]["mode"] == "live"

        r_ovr = await client.put(
            "/ads/context/override",
            json={"time_slot": "심야", "weather_label": "폭설", "temperature_c": -5.0, "is_weekend": True},
        )
        assert r_ovr.status_code == 200
        assert r_ovr.json()["context"]["mode"] == "override"
        assert r_ovr.json()["context"]["weather_label"] == "폭설"

        r_clr = await client.delete("/ads/context/override")
        assert r_clr.status_code == 200
        assert r_clr.json()["context"]["mode"] == "live"

        # 3) 비차단 트리거 및 결과 조회 (wait=true)
        img_b64 = base64.b64encode(_make_png_bytes(700, 500)).decode("ascii")
        r_trig = await client.post(
            "/ads/recommendations/trigger",
            json={"session_id": "sess_api_1", "car_num": "12가3456", "image_b64": img_b64},
        )
        assert r_trig.status_code == 202
        assert r_trig.json()["recommendation"]["status"] == "running"

        r_get = await client.get("/ads/recommendations/sess_api_1", params={"wait": True})
        assert r_get.status_code == 200
        rec = r_get.json()["recommendation"]
        assert rec["status"] == "completed"
        assert rec["matched_ad"]["ad"]["image_url"] == "/static/ads/images/bacchus.png"
        assert rec["matched_ad"]["ad"]["video_url"] == "/static/ads/videos/bacchus.mp4"
        assert "박카스" in rec["tts_message"]

        r_car = await client.get("/ads/recommendations/by-car/12가3456")
        assert r_car.status_code == 200
        assert r_car.json()["recommendation"]["session_id"] == "sess_api_1"


@pytest.mark.asyncio
async def test_put_car_triggers_ad_non_blocking_and_survives_ad_failure(tmp_path, monkeypatch):
    from src.core.dependencies import get_visit_car_use_case
    from src.main import app as main_app
    from src.presentation.api.v1.routers import car as car_router
    from tests.test_visit_car_use_case import Station

    # main app에 /ads 라우터가 등록되어 있는지 확인
    route_paths = set(main_app.openapi()["paths"].keys())
    assert "/ads/recommendations/trigger" in route_paths
    assert "/ads/context" in route_paths
    assert "/ads/catalog/upsert" in route_paths

    st = Station()
    clock = FakeClock(datetime(2026, 12, 1, 23, 30, 0))
    ctx_svc = ContextService(
        FakeWeatherClient(WeatherReading(temperature_c=2.0, weather_code=0, weather_label="맑음")),
        clock=clock,
    )
    store = ChromaAdStore(DeterministicEmbedder(), persist_dir=tmp_path / "car_hook_ads")
    store.upsert_ads([_sample_ad("ad_001")])

    class FakeLLM:
        async def analyze_situation(self, image_bytes, context, line_num=None):
            return SituationAnalysis(
                vehicle_type="경찰차" if line_num == 1 else "트럭",
                vehicle_features=["경광등"] if line_num == 1 else ["적재함"],
                situation_summary=f"{line_num}번 라인 차량",
                search_query="심야 경찰차 피로 회복",
            )

        async def generate_tts_message(self, analysis, matched_ad, context):
            return f"{analysis.vehicle_type} 운전자님, 박카스로 활력 챙기세요!"

    rec_svc = AdRecommendationService(ctx_svc, store, FakeLLM(), clock=clock)

    test_app = FastAPI()
    test_app.include_router(car_router.router)
    test_app.include_router(ad_router.router)
    test_app.dependency_overrides[get_visit_car_use_case] = lambda: st.visit_uc
    monkeypatch.setattr(car_router, "get_ad_recommendation_service", lambda: rec_svc)

    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1) 기존 호출 방식 (snapshot_b64 없음) → 정상 동작
        r_plain = await client.put("/car", json={"car_num": "11가1111", "is_line": True, "line_num": 1})
        assert r_plain.status_code == 200
        assert r_plain.json()["status"] == "ready"
        assert rec_svc.get_latest_by_car("11가1111") is None

        # 2) 스냅샷 + car_bbox 포함 정차 확정 → 2번 라인 비차단 광고 분석 트리거 및 by-line 조회
        img_b64 = base64.b64encode(_make_png_bytes(1280, 720)).decode("ascii")
        r_snap = await client.put(
            "/car",
            json={
                "car_num": "22나2222",
                "is_line": True,
                "line_num": 2,
                "snapshot_b64": img_b64,
                "car_bbox": [480, 390, 830, 650],
            },
        )
        assert r_snap.status_code == 200
        assert r_snap.json()["status"] == "waiting"

        done = await rec_svc.wait_for_session("22나2222", timeout=2.0)
        assert done is not None
        assert done.status == "completed"
        assert done.line_num == 2
        assert done.tts_message == "트럭 운전자님, 박카스로 활력 챙기세요!"

        # by-line 엔드포인트로 2번 라인 광고만 정확히 조회
        test_app.dependency_overrides[ad_router.get_ad_recommendation_service] = lambda: rec_svc
        r_line2 = await client.get("/ads/recommendations/by-line/2")
        assert r_line2.status_code == 200
        assert r_line2.json()["recommendation"]["car_num"] == "22나2222"
        assert r_line2.json()["recommendation"]["line_num"] == 2
        r_line1 = await client.get("/ads/recommendations/by-line/1")
        assert r_line1.status_code == 404

        # 3) 광고 서비스가 예외를 던져도 PUT /car 차량 진입 처리는 절대 실패하지 않음
        class BrokenService:
            def trigger(self, **kwargs):
                raise RuntimeError("ad pipeline exploded")

        monkeypatch.setattr(car_router, "get_ad_recommendation_service", lambda: BrokenService())
        r_broken = await client.put(
            "/car",
            json={"car_num": "33다3333", "is_line": True, "line_num": 1, "snapshot_b64": img_b64},
        )
        assert r_broken.status_code == 200
        assert r_broken.json()["success"] is True


def test_image_bbox_crop_focuses_on_target_vehicle():
    full_frame = _make_png_bytes(1280, 720)
    cropped = resize_image_bytes(full_frame, max_width=640, bbox=(540, 170, 770, 300), padding_ratio=0.15)
    with Image.open(BytesIO(cropped)) as out_img:
        # 230x130 박스 + 15% 여백 → 약 298x170 크기 (원본 1280x720보다 훨씬 작게 대상 차량만 잘림)
        assert 250 <= out_img.width <= 350
        assert 140 <= out_img.height <= 200


@pytest.mark.asyncio
async def test_weather_retry_cooldown_prevents_repeated_fetches_during_outage():
    clock = FakeClock(datetime(2026, 12, 1, 14, 0, 0))
    client = FakeWeatherClient(
        WeatherReading(temperature_c=10.0, weather_code=0, weather_label="맑음"),
        RuntimeError("network down"),
        WeatherReading(temperature_c=7.0, weather_code=61, weather_label="약한 비"),
        delay_seconds=0.01,
    )
    svc = ContextService(client, clock=clock, ttl_seconds=3600, retry_cooldown_seconds=60)

    first = await svc.get_context()
    assert (first.temperature_c, first.weather_stale) == (10.0, False)

    # TTL 만료 후 동시 요청 5건 중 1건만 외부 조회 실패하고 나머지는 쿨다운으로 즉시 stale 캐시 반환
    clock.advance(seconds=3601)
    burst = await asyncio.gather(*(svc.get_context() for _ in range(5)))
    assert client.calls == 2
    assert all(r.temperature_c == 10.0 and r.weather_stale is True and r.weather_source == "stale-cache" for r in burst)

    # 쿨다운(60초) 지나기 전 추가 요청도 외부 API를 두드리지 않음
    clock.advance(seconds=59)
    still_cooling = await svc.get_context()
    assert client.calls == 2
    assert still_cooling.weather_stale is True

    # 쿨다운 만료 후 재시도 성공 → 정상 갱신
    clock.advance(seconds=1)
    recovered = await svc.get_context()
    assert client.calls == 3
    assert (recovered.temperature_c, recovered.weather_label, recovered.weather_stale) == (7.0, "약한 비", False)


@pytest.mark.asyncio
async def test_session_store_cleans_stale_mappings_and_prevents_out_of_order_rollback(tmp_path):
    # 1) 같은 session_id의 line_num/car_num 변경 시 이전 매핑 제거
    store_mem = AdSessionStore()
    now = datetime(2026, 12, 1, 15, 0, 0)
    from src.domain.ad.value_objects import AdRecommendation

    rec_l1 = AdRecommendation(
        session_id="S1", car_num="11가1111", line_num=1, status="running", created_at=now, updated_at=now
    )
    store_mem.put(rec_l1, bump_order=True)
    assert store_mem.get_latest_by_line(1).session_id == "S1"
    assert store_mem.get_latest_by_car("11가1111").session_id == "S1"

    rec_l2 = AdRecommendation(
        session_id="S1", car_num="22나2222", line_num=2, status="running", created_at=now, updated_at=now
    )
    store_mem.put(rec_l2, bump_order=True)
    assert store_mem.get_latest_by_line(1) is None
    assert store_mem.get_latest_by_car("11가1111") is None
    assert store_mem.get_latest_by_line(2).session_id == "S1"
    assert store_mem.get_latest_by_car("22나2222").session_id == "S1"

    # 2) 세션 A(라인1) → 세션 B(라인1) 순서로 시작 후 A가 B보다 늦게 끝나도 라인1 인덱스가 A로 되돌아가지 않음
    clock = FakeClock(now)  # 같은 시각(동률 created_at)에서도 등록 순번으로 최신성 판단
    ctx_svc = ContextService(
        FakeWeatherClient(WeatherReading(temperature_c=5.0, weather_code=0, weather_label="맑음")),
        clock=clock,
    )
    vec_store = ChromaAdStore(DeterministicEmbedder(), persist_dir=tmp_path / "order_ads")
    vec_store.upsert_ads([_sample_ad("ad_001")])

    class OutOfOrderLLM:
        async def analyze_situation(self, image_bytes, context, line_num=None):
            # 첫 번째 호출(A)은 느리게, 두 번째 호출(B)은 빠르게 끝나도록 지연
            if image_bytes == b"slow_A":
                await asyncio.sleep(0.08)
            else:
                await asyncio.sleep(0.01)
            return SituationAnalysis(
                vehicle_type="경찰차",
                vehicle_features=[],
                situation_summary="심야 순찰",
                search_query="심야 경찰차 피로 회복",
            )

        async def generate_tts_message(self, analysis, matched_ad, context):
            return "박카스로 피로를 풀어보세요."

    svc = AdRecommendationService(ctx_svc, vec_store, OutOfOrderLLM(), clock=clock)
    svc.trigger("sess_A", image_bytes=b"slow_A", car_num="11가1111", line_num=1)
    svc.trigger("sess_B", image_bytes=b"fast_B", car_num="11가1111", line_num=1)

    await svc.wait_for_session("sess_B", timeout=2.0)
    await svc.wait_for_session("sess_A", timeout=2.0)

    # A의 결과 레코드는 정상 저장되지만, 최신 라인/차량 인덱스는 여전히 sess_B를 가리켜야 함
    assert svc.get_result("sess_A").status == "completed"
    assert svc.get_result("sess_B").status == "completed"
    assert svc.get_latest_by_line(1).session_id == "sess_B"
    assert svc.get_latest_by_car("11가1111").session_id == "sess_B"


@pytest.mark.parametrize("bad_price", [-0.5, -1, 10.5, "-0.5", "10.5", True])
def test_ad_item_price_rejects_negative_and_float_values(bad_price):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AdItem.model_validate(
            {
                "id": "ad_bad_price",
                "search_document": "테스트 상품",
                "product_name": "테스트 상품",
                "price": bad_price,
            }
        )


def test_chroma_store_wraps_embedder_and_collection_errors_as_ad_store_error(tmp_path):
    from src.application.ad.ports import AdStoreError

    class BrokenEmbedder:
        def preload(self) -> None:
            return None

        def embed_passages(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("passage embed boom")

        def embed_query(self, text: str) -> list[float]:
            raise RuntimeError("query embed boom")

    store = ChromaAdStore(BrokenEmbedder(), persist_dir=tmp_path / "err_ads")
    with pytest.raises(AdStoreError, match="문서 임베딩 실패"):
        store.upsert_ads([_sample_ad("ad_001")])

    # 정상 적재 후 embed_query 실패 및 collection.get/count 실패가 AdStoreError로 변환되는지 검증
    good_store = ChromaAdStore(DeterministicEmbedder(), persist_dir=tmp_path / "err_ads2")
    good_store.upsert_ads([_sample_ad("ad_001")])
    good_store._embedder = BrokenEmbedder()
    with pytest.raises(AdStoreError, match="쿼리 임베딩 실패"):
        good_store.search("심야 피로", top_k=1)

    class BrokenCollection:
        def count(self):
            raise RuntimeError("count boom")

        def get(self, **kwargs):
            raise RuntimeError("get boom")

    good_store._collection = BrokenCollection()
    with pytest.raises(AdStoreError, match="건수 조회 실패"):
        good_store.count()
    with pytest.raises(AdStoreError, match="건수 조회 실패"):
        good_store.search("심야 피로", top_k=1)
    with pytest.raises(AdStoreError, match="목록 조회 실패"):
        good_store.list_ads()
