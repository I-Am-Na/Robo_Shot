"""단가를 가져오는 바깥 기능의 약속 (구현은 infrastructure/fuel_price)."""

from dataclasses import dataclass
from datetime import date
from typing import Protocol

from src.domain.car.value_objects import FuelType


class FuelPriceError(Exception):
    """단가 조회 실패 (키 없음, 네트워크, 응답 형식 오류)."""


@dataclass(frozen=True)
class FetchedPrices:
    prices: dict[FuelType, float]  # 원/L
    trade_date: date | None  # 가격 기준일 (한국석유공사 TRADE_DT)


class FuelPriceSource(Protocol):
    name: str  # 화면·API에 보여줄 출처 이름

    def fetch(self) -> FetchedPrices:
        """지금 평균 판매가. 실패하면 FuelPriceError."""
        ...
