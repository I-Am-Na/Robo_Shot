"""Open-Meteo Forecast API 클라이언트 (API 키 불필요, 2~3초 타임아웃)."""

from __future__ import annotations

from typing import Any

import httpx

from src.application.ad.ports import WeatherClientError, WeatherReading
from src.domain.ad.context_rules import map_wmo_weather_code

OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def parse_open_meteo_response(payload: dict[str, Any]) -> WeatherReading:
    """Open-Meteo JSON 응답에서 temperature_2m, weather_code를 파싱한다."""
    if not isinstance(payload, dict):
        raise WeatherClientError(f"Open-Meteo 응답 형식이 dict가 아닙니다: {type(payload).__name__}")
    current = payload.get("current")
    if not isinstance(current, dict):
        raise WeatherClientError(f"Open-Meteo 응답에 current 객체가 없습니다: {str(payload)[:200]}")

    raw_temp = current.get("temperature_2m")
    raw_code = current.get("weather_code")
    if raw_temp is None or raw_code is None:
        raise WeatherClientError(f"Open-Meteo current 필드가 누락되었습니다: {current}")

    try:
        temperature_c = float(raw_temp)
        weather_code = int(raw_code)
    except (TypeError, ValueError) as exc:
        raise WeatherClientError(f"Open-Meteo 숫자 파싱 실패: {current}") from exc

    return WeatherReading(
        temperature_c=temperature_c,
        weather_code=weather_code,
        weather_label=map_wmo_weather_code(weather_code),
    )


class OpenMeteoWeatherClient:
    """비동기 Open-Meteo Forecast API 조회 구현체."""

    def __init__(
        self,
        base_url: str = OPEN_METEO_FORECAST_URL,
        timeout: float = 2.5,
        timezone: str = "Asia/Seoul",
    ) -> None:
        self._base_url = base_url
        self._timeout = timeout
        self._timezone = timezone

    async def fetch(self, latitude: float, longitude: float) -> WeatherReading:
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,weather_code",
            "timezone": self._timezone,
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(self._base_url, params=params)
                response.raise_for_status()
                payload = response.json()
        except httpx.TimeoutException as exc:
            raise WeatherClientError(f"Open-Meteo 요청 타임아웃 ({self._timeout}s)") from exc
        except httpx.HTTPError as exc:
            raise WeatherClientError(f"Open-Meteo HTTP 오류: {exc}") from exc
        except ValueError as exc:
            raise WeatherClientError(f"Open-Meteo JSON 디코딩 실패: {exc}") from exc

        return parse_open_meteo_response(payload)
