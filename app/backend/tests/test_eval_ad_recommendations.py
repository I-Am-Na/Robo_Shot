"""광고 추천 품질 평가 스크립트(scripts/eval_ad_recommendations.py) 단위 테스트."""

from __future__ import annotations

from datetime import datetime
import json

import pytest

from scripts.eval_ad_recommendations import (
    EvalScenario,
    check_text_rules,
    evaluate_scenarios,
    format_summary_report,
    load_scenarios,
    scenario_template_json,
)
from src.application.ad.context_service import ContextService
from src.application.ad.ports import WeatherReading
from src.domain.ad.value_objects import AdItem, ContextOverride, SituationAnalysis
from src.infrastructure.ad.chroma_store import ChromaAdStore
from tests.test_ad_recommendation import DeterministicEmbedder, FakeClock, FakeWeatherClient


def _build_eval_store(tmp_path) -> ChromaAdStore:
    store = ChromaAdStore(DeterministicEmbedder(), persist_dir=tmp_path / "eval_chroma")
    store.upsert_ads(
        [
            AdItem(
                id="ad_001",
                search_document="박카스 D 피로회복제. 심야 운전, 야간 순찰 경찰차, 졸음 예방과 피로 회복 음료.",
                product_name="박카스 D",
                category="피로회복제",
                price=1000,
                fallback_tts_template="늦은 밤 고생 많으세요. 박카스 한 잔으로 피로를 풀어보세요.",
            ),
            AdItem(
                id="ad_002",
                search_document="하루 온팩 핫팩. 추위 한파 겨울 영하 날씨 운전자 보온 용품.",
                product_name="하루 온팩",
                category="계절용품",
                price=1500,
                fallback_tts_template="날씨가 많이 춥습니다. 따뜻한 핫팩 챙겨가세요.",
            ),
        ]
    )
    return store


def test_check_text_rules_flags_length_and_forbidden_terms():
    assert check_text_rules(tts_message="늦은 밤 순찰 고생 많으세요. 박카스 한 병으로 활력 채워보세요!") == []

    warnings = check_text_rules(
        tts_message="짧아",
        situation_summary="30대 남성 운전자가 모형 차량을 운전 중",
    )
    assert any("길이" in w for w in warnings)
    assert any("개인정보" in w for w in warnings)

    toy_warnings = check_text_rules(tts_message="귀여운 장난감 모형 경찰차 손님, 박카스 한 잔 어떠세요?")
    assert any("금지어" in w for w in toy_warnings)


def test_load_scenarios_and_template(tmp_path):
    tpl = json.loads(scenario_template_json())
    assert isinstance(tpl, list) and tpl[0]["expected_ad_ids"] == ["ad_001"]

    path = tmp_path / "scenarios.json"
    path.write_text(json.dumps(tpl, ensure_ascii=False), encoding="utf-8")
    loaded = load_scenarios(path)
    assert len(loaded) == 1
    assert loaded[0].name == tpl[0]["name"]


@pytest.mark.asyncio
async def test_evaluate_scenarios_retrieval_and_e2e_modes(tmp_path):
    store = _build_eval_store(tmp_path)
    scenarios = [
        EvalScenario(
            name="심야 경찰차",
            override=ContextOverride(time_slot="심야", weather_label="맑음", temperature_c=4.0, is_weekend=False),
            query="심야 야간 순찰 경찰차 피로 회복",
            expected_ad_ids=["ad_001"],
        ),
        EvalScenario(
            name="한파 트럭",
            override=ContextOverride(time_slot="새벽", weather_label="눈", temperature_c=-8.0, is_weekend=False),
            query="겨울 한파 추위 따뜻한 보온",
            expected_ad_ids=["ad_002"],
        ),
    ]

    # 1) retrieval 단독 평가
    ret_summary = await evaluate_scenarios(scenarios, store=store, mode="retrieval", top_k=2)
    assert ret_summary.hit_at_1_count == 2
    assert ret_summary.hit_at_1_rate == 1.0
    assert ret_summary.avg_top1_similarity is not None and ret_summary.avg_top1_similarity > 0.99

    # 2) e2e 평가 (Fake LLM)
    class FakeEvalLLM:
        async def analyze_situation(self, image_bytes, context):
            if context.time_slot == "심야":
                return SituationAnalysis(
                    vehicle_type="경찰차",
                    vehicle_features=["경광등"],
                    situation_summary="심야 순찰 중인 경찰차",
                    search_query="심야 야간 순찰 경찰차 피로 회복",
                )
            return SituationAnalysis(
                vehicle_type="트럭",
                vehicle_features=["적재함"],
                situation_summary="한파 새벽 배송 중인 트럭",
                search_query="겨울 한파 추위 따뜻한 보온",
            )

        async def generate_tts_message(self, analysis, matched_ad, context):
            return f"안전 운행하세요! 지금 딱 어울리는 {matched_ad.ad.product_name} 제품을 추천해 드립니다."

    ctx_svc = ContextService(
        FakeWeatherClient(WeatherReading(temperature_c=10.0, weather_code=0, weather_label="맑음")),
        clock=FakeClock(datetime(2026, 12, 1, 12, 0, 0)),
    )
    e2e_summary = await evaluate_scenarios(
        scenarios,
        store=store,
        mode="e2e",
        top_k=2,
        context_service=ctx_svc,
        llm=FakeEvalLLM(),
    )
    assert e2e_summary.hit_at_1_count == 2
    assert e2e_summary.hit_at_k_count == 2
    assert e2e_summary.fallback_tts_count == 0
    assert e2e_summary.warning_count == 0

    report = format_summary_report(e2e_summary)
    assert "Hit@1: 2/2 (100.0%)" in report
    assert "심야 경찰차" in report


@pytest.mark.asyncio
async def test_evaluate_scenarios_and_cli_reject_non_positive_top_k(tmp_path):
    from scripts.eval_ad_recommendations import main as eval_main

    store = _build_eval_store(tmp_path)
    with pytest.raises(ValueError, match="1 이상"):
        await evaluate_scenarios([], store=store, mode="retrieval", top_k=0)
    with pytest.raises(SystemExit) as exc_info:
        eval_main(["--top-k", "0", "--print-template"])
    assert exc_info.value.code != 0
