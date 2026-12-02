"""시간·날씨 컨텍스트 수집 서비스 (1시간 인메모리 캐시 + Stale-if-Error 폴백 + 시연용 Override)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from src.application.ad.ports import WeatherClient, WeatherClientError, WeatherReading
from src.domain.ad.context_rules import build_local_time_metadata
from src.domain.ad.value_objects import ContextMode, ContextOverride, EnvironmentContext, WeatherSource

logger = logging.getLogger(__name__)

_TIME_SLOT_REPRESENTATIVE_HOURS: dict[str, int] = {
    "심야": 2,
    "새벽": 5,
    "오전": 9,
    "오후": 14,
    "저녁": 19,
    "밤": 22,
}


class ContextService:
    """로컬 KST 시간 메타데이터와 Open-Meteo 날씨(TTL 캐싱)를 조합한다.

    - 평상시(`live`): KST 로컬 시각 계산 + 날씨 1시간(기본 3,600초) 인메모리 캐싱.
    - `asyncio.Lock`으로 TTL 만료 시 동시 요청의 중복 외부 API 호출을 방지한다.
    - TTL 만료 후 API 실패/타임아웃 시 예외를 던지지 않고 직전 유효 캐시를 유지한다(Stale-if-Error).
    - 콜드 스타트 실패 시에도 안전한 기본값으로 응답한다.
    - 시연용 `override` 모드에서는 지정한 시간대·날씨·기온·주말 여부를 즉시 덮어쓴다.
    """

    def __init__(
        self,
        weather_client: WeatherClient,
        clock: Callable[[], datetime],
        latitude: float = 37.5665,
        longitude: float = 126.9780,
        ttl_seconds: int = 3600,
        retry_cooldown_seconds: int = 60,
        default_temperature_c: float = 20.0,
        default_weather_label: str = "맑음",
    ) -> None:
        self._weather_client = weather_client
        self._clock = clock
        self._latitude = latitude
        self._longitude = longitude
        self._ttl_seconds = max(0, ttl_seconds)
        self._retry_cooldown_seconds = max(0, retry_cooldown_seconds)
        self._default_temp = default_temperature_c
        self._default_label = default_weather_label

        self._lock = asyncio.Lock()
        self._cached_weather: WeatherReading | None = None
        self._cached_at: datetime | None = None
        self._next_retry_at: datetime | None = None
        self._override: ContextOverride | None = None

    @property
    def mode(self) -> ContextMode:
        return "override" if self._override is not None else "live"

    def get_override(self) -> ContextOverride | None:
        return self._override

    def set_override(self, override: ContextOverride) -> EnvironmentContext:
        """시연용 Override 모드를 활성화하고 즉시 적용된 컨텍스트를 반환한다."""
        self._override = override
        return self._build_override_context(override)

    def clear_override(self) -> None:
        """시연용 Override 모드를 해제하고 live 모드로 복귀한다."""
        self._override = None

    async def get_context(self, force_refresh: bool = False) -> EnvironmentContext:
        """현재 시간·날씨 컨텍스트를 반환한다. override 모드이면 즉시 강제 값을 적용한다."""
        override = self._override
        if override is not None:
            return self._build_override_context(override)

        now = self._clock()
        date_str, day_of_week, is_weekend, hour, time_slot = build_local_time_metadata(now)

        if not force_refresh and self._is_cache_fresh(now):
            cached = self._cached_weather
            assert cached is not None
            return EnvironmentContext(
                mode="live",
                date=date_str,
                day_of_week=day_of_week,
                is_weekend=is_weekend,
                hour=hour,
                time_slot=time_slot,
                temperature_c=cached.temperature_c,
                weather_code=cached.weather_code,
                weather_label=cached.weather_label,
                weather_stale=False,
                weather_source="open-meteo",
            )

        if not force_refresh and self._is_in_retry_cooldown(now):
            return self._build_stale_or_default_context(
                date_str=date_str,
                day_of_week=day_of_week,
                is_weekend=is_weekend,
                hour=hour,
                time_slot=time_slot,
            )

        async with self._lock:
            now = self._clock()
            date_str, day_of_week, is_weekend, hour, time_slot = build_local_time_metadata(now)

            if not force_refresh and self._is_cache_fresh(now):
                cached = self._cached_weather
                assert cached is not None
                return EnvironmentContext(
                    mode="live",
                    date=date_str,
                    day_of_week=day_of_week,
                    is_weekend=is_weekend,
                    hour=hour,
                    time_slot=time_slot,
                    temperature_c=cached.temperature_c,
                    weather_code=cached.weather_code,
                    weather_label=cached.weather_label,
                    weather_stale=False,
                    weather_source="open-meteo",
                )

            if not force_refresh and self._is_in_retry_cooldown(now):
                return self._build_stale_or_default_context(
                    date_str=date_str,
                    day_of_week=day_of_week,
                    is_weekend=is_weekend,
                    hour=hour,
                    time_slot=time_slot,
                )

            try:
                reading = await self._weather_client.fetch(self._latitude, self._longitude)
            except (WeatherClientError, TimeoutError) as exc:
                self._mark_retry_cooldown()
                logger.warning("날씨 조회 실패 (폴백 사용): %s", exc)
                return self._build_stale_or_default_context(
                    date_str=date_str,
                    day_of_week=day_of_week,
                    is_weekend=is_weekend,
                    hour=hour,
                    time_slot=time_slot,
                )
            except Exception as exc:  # noqa: BLE001 - 어떤 예외도 주유 흐름을 막지 않는다
                self._mark_retry_cooldown()
                logger.warning("날씨 조회 중 예기치 않은 오류 (폴백 사용): %s", exc)
                return self._build_stale_or_default_context(
                    date_str=date_str,
                    day_of_week=day_of_week,
                    is_weekend=is_weekend,
                    hour=hour,
                    time_slot=time_slot,
                )

            self._cached_weather = reading
            self._cached_at = self._clock()
            self._next_retry_at = None
            return EnvironmentContext(
                mode="live",
                date=date_str,
                day_of_week=day_of_week,
                is_weekend=is_weekend,
                hour=hour,
                time_slot=time_slot,
                temperature_c=reading.temperature_c,
                weather_code=reading.weather_code,
                weather_label=reading.weather_label,
                weather_stale=False,
                weather_source="open-meteo",
            )

    def _is_cache_fresh(self, now: datetime) -> bool:
        if self._cached_weather is None or self._cached_at is None:
            return False
        elapsed = (now - self._cached_at).total_seconds()
        return 0 <= elapsed < self._ttl_seconds

    def _is_in_retry_cooldown(self, now: datetime) -> bool:
        if self._next_retry_at is None or self._retry_cooldown_seconds <= 0:
            return False
        return now < self._next_retry_at

    def _mark_retry_cooldown(self) -> None:
        if self._retry_cooldown_seconds > 0:
            self._next_retry_at = self._clock() + timedelta(seconds=self._retry_cooldown_seconds)
        else:
            self._next_retry_at = None

    def _build_stale_or_default_context(
        self,
        *,
        date_str: str,
        day_of_week: str,
        is_weekend: bool,
        hour: int,
        time_slot,
    ) -> EnvironmentContext:
        if self._cached_weather is not None:
            cached = self._cached_weather
            source: WeatherSource = "stale-cache"
            return EnvironmentContext(
                mode="live",
                date=date_str,
                day_of_week=day_of_week,
                is_weekend=is_weekend,
                hour=hour,
                time_slot=time_slot,
                temperature_c=cached.temperature_c,
                weather_code=cached.weather_code,
                weather_label=cached.weather_label,
                weather_stale=True,
                weather_source=source,
            )
        return EnvironmentContext(
            mode="live",
            date=date_str,
            day_of_week=day_of_week,
            is_weekend=is_weekend,
            hour=hour,
            time_slot=time_slot,
            temperature_c=self._default_temp,
            weather_code=None,
            weather_label=self._default_label,
            weather_stale=True,
            weather_source="default",
        )

    def _build_override_context(self, override: ContextOverride) -> EnvironmentContext:
        now = self._clock()
        date_str, day_of_week, is_weekend, hour, time_slot = build_local_time_metadata(now)
        effective_slot = override.time_slot if override.time_slot is not None else time_slot
        effective_hour = (
            _TIME_SLOT_REPRESENTATIVE_HOURS[override.time_slot]
            if override.time_slot is not None
            else hour
        )
        cached = self._cached_weather
        return EnvironmentContext(
            mode="override",
            date=date_str,
            day_of_week=override.day_of_week if override.day_of_week is not None else day_of_week,
            is_weekend=override.is_weekend if override.is_weekend is not None else is_weekend,
            hour=effective_hour,
            time_slot=effective_slot,
            temperature_c=(
                override.temperature_c
                if override.temperature_c is not None
                else (cached.temperature_c if cached is not None else self._default_temp)
            ),
            weather_code=None if override.weather_label is not None else (cached.weather_code if cached else None),
            weather_label=(
                override.weather_label
                if override.weather_label is not None
                else (cached.weather_label if cached is not None else self._default_label)
            ),
            weather_stale=False,
            weather_source="override",
        )
