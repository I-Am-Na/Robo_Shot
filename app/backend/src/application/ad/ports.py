"""상황 인식 맞춤형 광고 추천 기능의 바깥 연동 포트 (구현은 infrastructure/ad)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from src.domain.ad.value_objects import (
    AdItem,
    EnvironmentContext,
    MatchedAd,
    SituationAnalysis,
)


class WeatherClientError(Exception):
    """외부 날씨 API 조회 또는 응답 파싱 실패."""


class AdLLMError(Exception):
    """LLM 상황 분석 또는 TTS 멘트 생성 실패."""


class AdStoreError(Exception):
    """벡터 DB(ChromaDB) 적재 또는 검색 실패."""


@dataclass(frozen=True)
class WeatherReading:
    """날씨 API에서 조회한 현재 기온 및 WMO 날씨 정보."""

    temperature_c: float
    weather_code: int
    weather_label: str


class WeatherClient(Protocol):
    async def fetch(self, latitude: float, longitude: float) -> WeatherReading:
        """현재 기온 및 날씨 코드 조회. 실패 시 WeatherClientError."""
        ...


class TextEmbedder(Protocol):
    def preload(self) -> None:
        """임베딩 모델을 메모리에 선로딩한다."""
        ...

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        """문서 적재용 임베딩 (내부에서 'passage: ' 접두어 강제)."""
        ...

    def embed_query(self, text: str) -> list[float]:
        """검색 쿼리용 임베딩 (내부에서 'query: ' 접두어 강제)."""
        ...


class AdVectorStore(Protocol):
    def upsert_ads(self, ads: list[AdItem]) -> int:
        """광고 목록을 멱등성 있게 upsert하고 처리 건수를 반환한다."""
        ...

    def search(self, query: str, top_k: int = 1) -> list[MatchedAd]:
        """코사인 유사도 기반 Top-K 광고 매칭."""
        ...

    def list_ads(self) -> list[AdItem]:
        """저장된 전체 광고 목록 조회."""
        ...

    def count(self) -> int:
        """저장된 광고 총 개수."""
        ...


class AdRecommendationLLM(Protocol):
    async def analyze_situation(
        self,
        image_bytes: bytes | None,
        context: EnvironmentContext,
        line_num: int | None = None,
    ) -> SituationAnalysis:
        """1차 멀티모달 호출: 차량 외형 + 시간·날씨(+ 라인 위치 힌트) → 상황 요약 및 검색 쿼리."""
        ...

    async def generate_tts_message(
        self,
        analysis: SituationAnalysis,
        matched_ad: MatchedAd,
        context: EnvironmentContext,
    ) -> str:
        """2차 호출: 상황 요약 + 매칭 제품 정보 → 45자 내외 한국어 추천 멘트."""
        ...
