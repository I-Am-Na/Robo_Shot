"""OpenAI 멀티모달 상황 분석(1차 Structured Output) + 맞춤형 TTS 멘트 생성(2차 호출)."""

from __future__ import annotations

import asyncio
from typing import Any

from src.application.ad.ports import AdLLMError
from src.domain.ad.value_objects import EnvironmentContext, MatchedAd, SituationAnalysis
from src.infrastructure.ad.image_utils import prepare_image_data_url

SITUATION_SYSTEM_PROMPT = """당신은 무인 주유소 AI 어시스턴트의 상황 분석 모듈입니다.
관제 카메라 스냅샷 이미지와 현재 KST 시간·날씨 메타데이터를 결합해 주유소 방문 상황과 운전자 니즈를 분석하세요.

중요 규칙:
1. 테스트베드 환경상 이미지 속 차량이 실내 모형이나 장난감 차량처럼 보이더라도, 외형(경찰차, 구급차, 트럭, SUV, 스포츠카, 세단, 택시, 승합차 등)을 반드시 실제 차량으로 간주하고 시간·날씨와 결합해 현실적인 운전자 니즈를 추론하세요.
2. 운전자의 얼굴, 성별, 연령대, 신원, 번호판 문자열 등 개인정보는 절대 추론하거나 출력하지 마세요.
3. 전체 관제 카메라 화면에 차량이 2대 이상 함께 보일 경우, 지정된 대상 주유 라인 위치(1번 라인=화면 아래쪽/카메라에서 가까운 쪽, 2번 라인=화면 위쪽/카메라에서 먼 쪽)의 차량 1대만 분석하고 다른 라인 차량은 무시하세요.
4. search_query는 광고 상품 벡터 검색(ChromaDB)에 바로 쓰일 한국어 자연어 쿼리입니다. "차량 관리 용품", "안전 운전 용품", "주유소 방문" 같은 추상적인 단어만 나열하지 말고, 주유소·편의점에서 주유 중 바로 구매할 수 있는 품목(음료, 커피, 피로회복제, 계절·방한용품, 워셔액·발수코팅제·연료첨가제 등 간편 차량용품, 생수·물티슈 등 위생·편의용품) 중심으로 현재 운행 상황·시간대·기온·날씨에 맞는 구체적인 운전자 니즈를 서술형으로 작성하세요. 정비소 작업이나 대형 부품(에어컨 필터 교체, 스노우 체인, 선쉐이드, 시트 커버, 안개등 등)은 포함하지 마세요."""

TTS_SYSTEM_PROMPT = """당신은 무인 주유소 AI 안내원입니다.
상황 요약과 매칭된 상품 정보를 바탕으로 주유 대기 중인 운전자에게 들려줄 친근한 한국어 추천 멘트를 작성하세요.

규칙:
1. 1~2문장, 공백 포함 45자 내외로 간결하고 자연스럽게 작성하세요.
2. 마크다운, 이모지, 따옴표 없이 스피커(TTS)로 바로 읽을 수 있는 평문만 출력하세요.
3. 차량을 모형/장난감으로 부르거나 운전자의 개인정보를 추론·언급하지 마세요."""


LINE_POSITION_HINTS: dict[int, str] = {
    1: "1번 라인 (전체 관제 화면 기준 아래쪽 / 카메라에서 가까운 앞쪽 주유 구역)",
    2: "2번 라인 (전체 관제 화면 기준 위쪽 / 카메라에서 먼 뒤쪽 주유 구역)",
}


def _format_context_block(context: EnvironmentContext, line_num: int | None = None) -> str:
    day_type = "주말" if context.is_weekend else "평일"
    lines = [
        f"- 날짜/요일: {context.date} ({context.day_of_week}, {day_type})",
        f"- 시간대: {context.time_slot} ({context.hour}시 KST)",
        f"- 날씨/기온: {context.weather_label}, {context.temperature_c:.1f}°C (모드: {context.mode})",
    ]
    if line_num in LINE_POSITION_HINTS:
        lines.append(f"- 분석 대상 주유 라인: {LINE_POSITION_HINTS[line_num]}")
    return "\n".join(lines)


class OpenAIAdRecommender:
    """OpenAI Chat Completions 기반 2단계 광고 추천 LLM 어댑터."""

    def __init__(
        self,
        api_key: str,
        model: str,
        image_max_width: int = 640,
        client: Any | None = None,
    ) -> None:
        if not model:
            raise ValueError("OPENAI_MODEL 설정이 비어 있습니다.")
        if client is None:
            if not api_key:
                raise ValueError("OPENAI_API_KEY가 설정되지 않았습니다.")
            from openai import AsyncOpenAI

            client = AsyncOpenAI(api_key=api_key)

        self._client = client
        self._model = model
        self._image_max_width = image_max_width

    async def analyze_situation(
        self,
        image_bytes: bytes | None,
        context: EnvironmentContext,
        line_num: int | None = None,
    ) -> SituationAnalysis:
        user_content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": (
                    "다음 시간·날씨 메타데이터와 차량 스냅샷을 바탕으로 차량 특징, 상황 요약, "
                    "운전자 니즈 검색 쿼리(search_query)를 추출하세요.\n"
                    + _format_context_block(context, line_num=line_num)
                ),
            }
        ]
        if image_bytes:
            data_url = await asyncio.to_thread(
                prepare_image_data_url,
                image_bytes,
                max_width=self._image_max_width,
            )
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": data_url, "detail": "low"},
                }
            )

        messages = [
            {"role": "system", "content": SITUATION_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ]

        try:
            parse_fn = getattr(self._client.chat.completions, "parse", None)
            if parse_fn is None:
                parse_fn = self._client.beta.chat.completions.parse
            completion = await parse_fn(
                model=self._model,
                messages=messages,
                response_format=SituationAnalysis,
                temperature=0.2,
            )
        except Exception as exc:  # noqa: BLE001
            raise AdLLMError(f"1차 멀티모달 상황 분석 호출 실패: {exc}") from exc

        try:
            message = completion.choices[0].message
            parsed = getattr(message, "parsed", None)
            if isinstance(parsed, SituationAnalysis):
                return parsed
            if parsed is not None:
                return SituationAnalysis.model_validate(parsed)
            content = getattr(message, "content", None)
            if isinstance(content, str) and content.strip():
                return SituationAnalysis.model_validate_json(content)
        except Exception as exc:  # noqa: BLE001
            raise AdLLMError(f"1차 상황 분석 Structured Output 파싱 실패: {exc}") from exc

        raise AdLLMError("1차 상황 분석 응답이 비어 있습니다.")

    async def generate_tts_message(
        self,
        analysis: SituationAnalysis,
        matched_ad: MatchedAd,
        context: EnvironmentContext,
    ) -> str:
        ad = matched_ad.ad
        user_prompt = (
            f"[상황 요약]\n{analysis.situation_summary}\n"
            f"[차량 유형]\n{analysis.vehicle_type}\n"
            f"[시간·날씨]\n{_format_context_block(context)}\n"
            f"[추천 상품]\n"
            f"- 상품명: {ad.product_name}\n"
            f"- 카테고리: {ad.category or '기타'}\n"
            f"- 가격: {ad.price}원\n"
            f"- 소구 포인트: {ad.ad_copy_hint or ad.search_document}\n\n"
            "위 정보를 조합해 45자 내외의 친근한 1~2문장 한국어 안내 멘트를 작성하세요."
        )
        messages = [
            {"role": "system", "content": TTS_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        try:
            completion = await self._client.chat.completions.create(
                model=self._model,
                messages=messages,
                temperature=0.5,
                max_tokens=120,
            )
            content = completion.choices[0].message.content or ""
        except Exception as exc:  # noqa: BLE001
            raise AdLLMError(f"2차 TTS 멘트 생성 호출 실패: {exc}") from exc

        cleaned = content.strip().strip('"').strip("'")
        if not cleaned:
            raise AdLLMError("2차 TTS 멘트 생성 응답이 비어 있습니다.")
        return cleaned
