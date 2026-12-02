"""상황 인식 맞춤형 광고 도메인 값 객체 및 스키마.

- AdItem: 외부 JSON/DB/API에서 주입(upsert)받는 광고 데이터 표준 스키마.
- SituationAnalysis: gpt-4o 1차 멀티모달 호출의 Structured Output 스키마.
- EnvironmentContext / ContextOverride: 로컬 KST 시간 + 날씨 메타데이터 및 시연용 Override 상태.
- AdRecommendation: 백그라운드 분석 파이프라인의 최종 결과 (오디오 재생 없이 tts_message 텍스트만 포함).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

TimeSlot = Literal["심야", "새벽", "오전", "오후", "저녁", "밤"]
ContextMode = Literal["live", "override"]
WeatherSource = Literal["open-meteo", "stale-cache", "default", "override"]
RecommendationStatus = Literal["pending", "running", "completed", "fallback", "failed"]
LineNum = Literal[1, 2]

ChromaPrimitive = str | int | float | bool


class AdItem(BaseModel):
    """광고 상품 표준 스키마 (ChromaDB 적재·검색 및 프론트/TTS 전달 공용)."""

    id: str = Field(..., min_length=1, max_length=100, description="광고 고유 식별자 (upsert 키)")
    search_document: str = Field(..., min_length=1, description="벡터 임베딩·검색에 사용할 설명 문서")
    product_name: str = Field(..., min_length=1, max_length=200, description="제품명")
    category: str = Field(default="", max_length=100, description="카테고리")
    price: int = Field(default=0, ge=0, description="가격(원)")
    image_url: str = Field(default="", max_length=500, description="웹 UI 표시용 제품 이미지 URL")
    video_url: str = Field(default="", max_length=500, description="웹 UI 표시용 제품 동영상 URL")
    ad_copy_hint: str = Field(default="", max_length=500, description="TTS 멘트 생성 시 참고할 소구 포인트")
    fallback_tts_template: str = Field(
        default="",
        max_length=500,
        description="LLM 2차 호출 실패/타임아웃 시 사용할 폴백 TTS 문구",
    )

    @field_validator(
        "category",
        "image_url",
        "video_url",
        "ad_copy_hint",
        "fallback_tts_template",
        mode="before",
    )
    @classmethod
    def _none_to_empty_str(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value)

    @field_validator("price", mode="before")
    @classmethod
    def _none_to_zero_price(cls, value: Any) -> int:
        if value is None or value == "":
            return 0
        if isinstance(value, bool):
            raise ValueError("price는 0 이상의 정수여야 합니다.")
        if isinstance(value, float):
            raise ValueError("price에는 소수를 사용할 수 없습니다.")
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return 0
            try:
                parsed = int(stripped)
            except ValueError as exc:
                raise ValueError("price는 0 이상의 정수여야 합니다.") from exc
            if parsed < 0:
                raise ValueError("price는 0 이상이어야 합니다.")
            return parsed
        if isinstance(value, int):
            if value < 0:
                raise ValueError("price는 0 이상이어야 합니다.")
            return value
        raise ValueError("price는 0 이상의 정수여야 합니다.")

    def to_chroma_metadata(self) -> dict[str, ChromaPrimitive]:
        """ChromaDB 메타데이터 규격에 맞춰 평탄한 원시 타입(str/int/float/bool)만 반환한다."""
        return {
            "product_name": str(self.product_name or ""),
            "category": str(self.category or ""),
            "price": int(self.price if self.price is not None else 0),
            "image_url": str(self.image_url or ""),
            "video_url": str(self.video_url or ""),
            "ad_copy_hint": str(self.ad_copy_hint or ""),
            "fallback_tts_template": str(self.fallback_tts_template or ""),
        }

    @classmethod
    def from_chroma(cls, ad_id: str, document: str | None, metadata: dict[str, Any] | None) -> AdItem:
        """ChromaDB 조회 결과를 AdItem 도메인 모델로 복원한다."""
        meta = metadata or {}
        return cls(
            id=str(ad_id),
            search_document=str(document or ""),
            product_name=str(meta.get("product_name") or ""),
            category=str(meta.get("category") or ""),
            price=int(meta.get("price") or 0),
            image_url=str(meta.get("image_url") or ""),
            video_url=str(meta.get("video_url") or ""),
            ad_copy_hint=str(meta.get("ad_copy_hint") or ""),
            fallback_tts_template=str(meta.get("fallback_tts_template") or ""),
        )


class EnvironmentContext(BaseModel):
    """추천 파이프라인에 주입되는 시간·날씨 환경 컨텍스트."""

    mode: ContextMode = "live"
    date: str = Field(..., description="YYYY-MM-DD (KST)")
    day_of_week: str = Field(..., description="요일 (월요일~일요일)")
    is_weekend: bool = Field(..., description="주말 여부")
    hour: int = Field(..., ge=0, le=23, description="시(0~23, KST)")
    time_slot: TimeSlot = Field(..., description="시간대 라벨 (심야/새벽/오전/오후/저녁/밤)")
    temperature_c: float = Field(..., description="기온(섭씨)")
    weather_code: int | None = Field(default=None, description="Open-Meteo WMO 날씨 코드")
    weather_label: str = Field(..., description="한국어 날씨 라벨 (맑음, 흐림, 비, 눈 등)")
    weather_stale: bool = Field(default=False, description="장애 폴백(stale 캐시 또는 기본값) 사용 여부")
    weather_source: WeatherSource = Field(default="open-meteo", description="날씨 정보 출처")


class ContextOverride(BaseModel):
    """시연용 강제 컨텍스트 주입 설정. 지정된 항목만 live 값 위에 덮어쓴다."""

    time_slot: TimeSlot | None = None
    weather_label: str | None = Field(default=None, max_length=50)
    temperature_c: float | None = Field(default=None, ge=-60.0, le=60.0)
    is_weekend: bool | None = None
    day_of_week: str | None = Field(default=None, max_length=20)


class SituationAnalysis(BaseModel):
    """gpt-4o 1차 멀티모달 호출 Structured Output 스키마.

    필드 설명은 LLM 출력 스키마 가이드로 그대로 전달된다.
    """

    vehicle_type: str = Field(
        ...,
        description="관측된 차량 외형 종류 (예: 경찰차, 구급차, SUV, 세단, 트럭, 스포츠카, 택시, 승합차 등). 모형 차량이라도 실제 차량 종류로 기재.",
    )
    vehicle_features: list[str] = Field(
        default_factory=list,
        description="차량 외형 특징 목록 (색상, 차체 형태, 경광등/루프랙/적재함 등). 운전자 얼굴·성별·연령 등 개인정보는 절대 포함하지 말 것.",
    )
    situation_summary: str = Field(
        ...,
        description="차량 외형과 시간대·날씨·주말 여부를 결합한 1~2문장 한국어 상황 요약.",
    )
    search_query: str = Field(
        ...,
        description="ChromaDB 광고 벡터 검색에 사용할 구체적 운전자 니즈 중심의 자연어 한국어 검색 문장(추상적 '용품' 대신 시야 확보·피로 회복·보온·수분 보충·모닝 커피 등 구체적 니즈와 상황 포함).",
    )


class MatchedAd(BaseModel):
    """벡터 검색으로 매칭된 광고 1건과 코사인 유사도."""

    ad: AdItem
    similarity: float = Field(..., description="코사인 유사도 (1 - distance)")
    distance: float = Field(..., description="ChromaDB 코사인 거리")


class AdRecommendation(BaseModel):
    """세션별 맞춤형 광고 추천 결과.

    오디오 Half-Duplex 충돌 방지를 위해 실제 오디오 재생은 하지 않고 tts_message 텍스트만 제공한다.
    """

    session_id: str
    car_num: str | None = None
    line_num: LineNum | None = Field(default=None, description="광고를 표시할 주유 라인 번호 (1: 카메라 가까운 앞라인, 2: 카메라 먼 뒷라인)")
    status: RecommendationStatus
    context: EnvironmentContext | None = None
    analysis: SituationAnalysis | None = None
    matched_ad: MatchedAd | None = None
    candidates: list[MatchedAd] = Field(default_factory=list)
    tts_message: str = ""
    used_fallback_tts: bool = False
    error: str | None = None
    created_at: datetime
    updated_at: datetime

