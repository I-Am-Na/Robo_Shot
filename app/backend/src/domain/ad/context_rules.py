"""시간대 분류, WMO 날씨 코드 매핑, 폴백 TTS 해석 등 순수 도메인 규칙."""

from __future__ import annotations

from datetime import datetime

from src.domain.ad.value_objects import AdItem, EnvironmentContext, SituationAnalysis, TimeSlot

KOREAN_WEEKDAYS: tuple[str, ...] = (
    "월요일",
    "화요일",
    "수요일",
    "목요일",
    "금요일",
    "토요일",
    "일요일",
)

# Open-Meteo WMO Weather interpretation codes (WW) -> 한국어 날씨 라벨
WMO_WEATHER_LABELS: dict[int, str] = {
    0: "맑음",
    1: "대체로 맑음",
    2: "구름 조금",
    3: "흐림",
    45: "안개",
    48: "짙은 안개",
    51: "약한 이슬비",
    53: "이슬비",
    55: "강한 이슬비",
    56: "어는 이슬비",
    57: "강한 어는 이슬비",
    61: "약한 비",
    63: "비",
    65: "강한 비",
    66: "어는 비",
    67: "강한 어는 비",
    71: "약한 눈",
    73: "눈",
    75: "강한 눈",
    77: "싸락눈",
    80: "약한 소나기",
    81: "소나기",
    82: "강한 소나기",
    85: "약한 눈보라",
    86: "눈보라",
    95: "뇌우",
    96: "우박을 동반한 뇌우",
    99: "강한 우박 뇌우",
}

DEFAULT_FALLBACK_TTS = "주유가 진행되는 동안 잠시 쉬어가세요. 오늘도 안전 운전하시기 바랍니다."


def classify_time_slot(hour: int) -> TimeSlot:
    """0~23시(KST)를 6개 한국어 시간대 라벨로 분류한다."""
    if not 0 <= hour <= 23:
        raise ValueError(f"hour는 0~23 사이여야 합니다: {hour}")
    if hour < 4:
        return "심야"
    if hour < 7:
        return "새벽"
    if hour < 12:
        return "오전"
    if hour < 18:
        return "오후"
    if hour < 21:
        return "저녁"
    return "밤"


def map_wmo_weather_code(weather_code: int | None, default: str = "맑음") -> str:
    """Open-Meteo WMO 코드를 한국어 날씨 라벨로 변환한다."""
    if weather_code is None:
        return default
    return WMO_WEATHER_LABELS.get(int(weather_code), default)


def build_local_time_metadata(now: datetime) -> tuple[str, str, bool, int, TimeSlot]:
    """로컬 KST 시각에서 (날짜, 요일, 주말 여부, 시, 시간대 라벨)을 계산한다."""
    weekday = now.weekday()  # 0=월 .. 6=일
    return (
        now.strftime("%Y-%m-%d"),
        KOREAN_WEEKDAYS[weekday],
        weekday >= 5,
        now.hour,
        classify_time_slot(now.hour),
    )


def resolve_fallback_tts(ad: AdItem | None) -> str:
    """LLM 2차 호출 실패/타임아웃 시 사용할 안전한 폴백 TTS 문구를 반환한다."""
    if ad is not None:
        template = (ad.fallback_tts_template or "").strip()
        if template:
            return template
        name = (ad.product_name or "").strip()
        if name:
            return f"주유하시는 동안 {name} 제품을 만나보세요. 오늘도 안전 운전하세요."
    return DEFAULT_FALLBACK_TTS


def build_fallback_analysis(context: EnvironmentContext) -> SituationAnalysis:
    """1차 멀티모달 LLM 호출 실패/미설정 시 시간·날씨 기반 최소 검색 쿼리를 구성한다."""
    day_type = "주말" if context.is_weekend else "평일"
    summary = (
        f"{day_type} {context.time_slot}, {context.weather_label}({context.temperature_c:.0f}도) "
        "환경에서 주유소에 방문한 차량입니다."
    )
    query = (
        f"{day_type} {context.time_slot} {context.weather_label} 기온 {context.temperature_c:.0f}도 "
        "운전자 주유 대기 중 추천 상품 음료 차량용품"
    )
    return SituationAnalysis(
        vehicle_type="일반 차량",
        vehicle_features=[],
        situation_summary=summary,
        search_query=query,
    )

