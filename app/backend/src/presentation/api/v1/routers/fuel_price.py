"""주유 단가 API: 지금 모의 주유에 쓰는 단가(전국 평균 판매가)와 그 출처·기준일."""

from fastapi import APIRouter

from src.core.dependencies import fuel_prices
from src.domain.car.value_objects import FuelType
from src.presentation.api.v1.schemas import FuelPriceResponse

router = APIRouter(tags=["fuel-price"])


@router.get("/fuel-prices", response_model=FuelPriceResponse)
async def get_fuel_prices():
    s = fuel_prices.snapshot
    return FuelPriceResponse(
        success=True,
        message=s.error or "",
        gasoline=s.prices[FuelType.GASOLINE],
        diesel=s.prices[FuelType.DIESEL],
        source=s.source,
        trade_date=s.trade_date,
        fetched_at=s.fetched_at,
    )
