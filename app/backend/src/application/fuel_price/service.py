"""주유 단가 보관: refresh_hours(설정 기본 1시간)마다 평균 판매가를 새로 받는다.

- 모의 주유 단가(GET /robot/task 의 unit_price)와 음성 주문의 리터 → 금액 환산이 이 값을 쓴다.
- 받기에 실패하면 마지막으로 받은 값을 계속 쓰고, 한 번도 못 받았으면 설정의 기본 단가를 쓴다.
- 주유 1건의 단가는 로봇이 시작할 때 받은 값으로 고정된다 (주유 도중 갱신돼도 바뀌지 않음).
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from src.application.fuel_price.ports import FuelPriceError, FuelPriceSource
from src.domain.car.value_objects import FuelType

logger = logging.getLogger(__name__)

SOURCE_DEFAULT = "default"


@dataclass(frozen=True)
class FuelPriceSnapshot:
    prices: dict[FuelType, float]  # 원/L
    source: str  # 한국석유공사 등 출처 이름, 기본값이면 "default"
    trade_date: date | None  # 가격 기준일
    fetched_at: datetime | None  # 마지막으로 받은 시각 (기본값이면 None)
    error: str | None = None  # 마지막 갱신 실패 이유


class FuelPriceService:
    def __init__(
        self,
        source: FuelPriceSource | None,
        defaults: dict[FuelType, float],
        clock: Callable[[], datetime],
        refresh_hours: float = 1.0,
        retry_minutes: float = 10.0,
    ):
        self._source = source
        self._clock = clock
        self._refresh = timedelta(hours=refresh_hours)
        self._retry = timedelta(minutes=retry_minutes)
        self._snapshot = FuelPriceSnapshot(prices=dict(defaults), source=SOURCE_DEFAULT, trade_date=None, fetched_at=None)
        self._last_try: datetime | None = None
        self._lock = asyncio.Lock()

    @property
    def snapshot(self) -> FuelPriceSnapshot:
        return self._snapshot

    def unit_prices(self) -> dict[FuelType, float]:
        return dict(self._snapshot.prices)

    def is_stale(self) -> bool:
        """새로 받을 때가 됐는지: 받은 지 refresh_hours 지남 (실패했으면 retry_minutes 뒤 다시)."""
        if self._source is None:
            return False
        now = self._clock()
        if self._snapshot.fetched_at is not None and now - self._snapshot.fetched_at < self._refresh:
            return False
        return self._last_try is None or now - self._last_try >= self._retry

    async def refresh(self, force: bool = False) -> FuelPriceSnapshot:
        """필요하면(또는 force) 새로 받는다. 실패해도 예외 없이 지금 값을 돌려준다."""
        async with self._lock:
            if self._source is None or not (force or self.is_stale()):
                return self._snapshot
            self._last_try = self._clock()
            try:
                fetched = await asyncio.to_thread(self._source.fetch)
            except FuelPriceError as e:
                self._snapshot = _with_error(self._snapshot, str(e))
                logger.warning("주유 단가 갱신 실패 (지금 값 유지: %s): %s", self._snapshot.source, e)
                return self._snapshot
            prices = dict(self._snapshot.prices)
            prices.update({k: v for k, v in fetched.prices.items() if v > 0})
            self._snapshot = FuelPriceSnapshot(
                prices=prices, source=self._source.name, trade_date=fetched.trade_date, fetched_at=self._clock()
            )
            logger.info(
                "주유 단가 갱신 (%s, 기준일 %s): %s",
                self._source.name, fetched.trade_date, {k.value: v for k, v in prices.items()},
            )
            return self._snapshot

    async def run_forever(self, check_seconds: float = 60.0) -> None:
        """서버가 켜져 있는 동안 주기적으로 확인해 refresh_hours 마다 갱신한다."""
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - 예상 못 한 오류에도 갱신 루프는 멈추지 않는다 (retry_minutes 뒤 다시)
                logger.exception("주유 단가 갱신 중 예상 못 한 오류 (지금 값 유지)")
            await asyncio.sleep(check_seconds)


def _with_error(s: FuelPriceSnapshot, error: str) -> FuelPriceSnapshot:
    return FuelPriceSnapshot(
        prices=s.prices, source=s.source, trade_date=s.trade_date, fetched_at=s.fetched_at, error=error
    )
