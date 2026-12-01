"""주유 단가: 12시간 갱신·실패 시 유지·한국석유공사 응답 해석."""

from datetime import date, datetime, timedelta

import pytest

from src.application.fuel_price.ports import FetchedPrices, FuelPriceError
from src.application.fuel_price.service import SOURCE_DEFAULT, FuelPriceService
from src.domain.car.value_objects import FuelType
from src.infrastructure.fuel_price.knoc import parse_avg_all_price

G, D = FuelType.GASOLINE, FuelType.DIESEL
DEFAULTS = {G: 1700.0, D: 1600.0}


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 1, 9, 0)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class FakeSource:
    name = "knoc"

    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    def fetch(self):
        self.calls += 1
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _prices(g, d, day=date(2026, 12, 1)):
    return FetchedPrices(prices={G: g, D: d}, trade_date=day)


@pytest.mark.asyncio
async def test_without_source_uses_defaults():
    svc = FuelPriceService(None, DEFAULTS, Clock())
    s = await svc.refresh()
    assert s.source == SOURCE_DEFAULT
    assert svc.unit_prices() == DEFAULTS


@pytest.mark.asyncio
async def test_refreshes_only_every_12_hours():
    clock = Clock()
    src = FakeSource(_prices(1650.5, 1520.3), _prices(1660.0, 1530.0, date(2026, 12, 2)))
    svc = FuelPriceService(src, DEFAULTS, clock, refresh_hours=12)

    s = await svc.refresh()
    assert (s.source, svc.unit_prices()) == ("knoc", {G: 1650.5, D: 1520.3})
    assert s.trade_date == date(2026, 12, 1)

    clock.advance(hours=11, minutes=59)
    await svc.refresh()
    assert src.calls == 1  # 12시간 전에는 다시 받지 않음

    clock.advance(minutes=1)
    await svc.refresh()
    assert src.calls == 2
    assert svc.unit_prices() == {G: 1660.0, D: 1530.0}


@pytest.mark.asyncio
async def test_failure_keeps_last_prices_and_retries_after_30_minutes():
    clock = Clock()
    src = FakeSource(_prices(1650.0, 1520.0), FuelPriceError("timeout"), _prices(1670.0, 1540.0))
    svc = FuelPriceService(src, DEFAULTS, clock, refresh_hours=12, retry_minutes=30)
    await svc.refresh()

    clock.advance(hours=12)
    s = await svc.refresh()
    assert svc.unit_prices() == {G: 1650.0, D: 1520.0}  # 실패해도 마지막 값 유지
    assert s.error == "timeout"

    clock.advance(minutes=10)
    await svc.refresh()
    assert src.calls == 2  # 실패 직후 바로 다시 두드리지 않음

    clock.advance(minutes=20)
    s = await svc.refresh()
    assert src.calls == 3
    assert svc.unit_prices() == {G: 1670.0, D: 1540.0}
    assert s.error is None


@pytest.mark.asyncio
async def test_first_failure_falls_back_to_defaults():
    svc = FuelPriceService(FakeSource(FuelPriceError("no key")), DEFAULTS, Clock())
    s = await svc.refresh()
    assert s.source == SOURCE_DEFAULT
    assert svc.unit_prices() == DEFAULTS


def test_parse_knoc_avg_all_price():
    body = {"RESULT": {"OIL": [
        {"TRADE_DT": "20261201", "PRODCD": "B034", "PRODNM": "고급휘발유", "PRICE": "1912.40"},
        {"TRADE_DT": "20261201", "PRODCD": "B027", "PRODNM": "보통휘발유", "PRICE": "1,650.12"},
        {"TRADE_DT": "20261201", "PRODCD": "D047", "PRODNM": "자동차용경유", "PRICE": "1520.55"},
        {"TRADE_DT": "20261201", "PRODCD": "K015", "PRODNM": "자동차용부탄", "PRICE": "1010.00"},
    ]}}
    r = parse_avg_all_price(body)
    assert r.prices == {G: 1650.12, D: 1520.55}
    assert r.trade_date == date(2026, 12, 1)


@pytest.mark.parametrize("body", [
    {"RESULT": {"OIL": [{"PRODCD": "B027", "PRICE": "1650"}]}},  # 경유 없음
    {"error": "invalid key"},
    {"RESULT": {"OIL": None}},  # OIL 이 null
    {"RESULT": {"OIL": "B027"}},  # OIL 이 목록이 아님
    {"RESULT": {"OIL": [None, {"PRODCD": "D047", "PRICE": "1500"}]}},  # 항목이 객체가 아님
    {"RESULT": {"OIL": [{"PRODCD": "B027", "PRICE": "0"}, {"PRODCD": "D047", "PRICE": "1500"}]}},
])
def test_parse_rejects_bad_responses(body):
    with pytest.raises(FuelPriceError):
        parse_avg_all_price(body)


def test_parse_xml_response():
    from src.infrastructure.fuel_price.knoc import parse_response_text

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<RESULT>
  <OIL><TRADE_DT>20261201</TRADE_DT><PRODCD>B027</PRODCD><PRODNM>보통휘발유</PRODNM><PRICE>1650.12</PRICE><DIFF>+0.51</DIFF></OIL>
  <OIL><TRADE_DT>20261201</TRADE_DT><PRODCD>D047</PRODCD><PRODNM>자동차용경유</PRODNM><PRICE>1520.55</PRICE><DIFF>-0.10</DIFF></OIL>
</RESULT>"""
    r = parse_response_text(xml)
    assert r.prices == {G: 1650.12, D: 1520.55}
    assert r.trade_date == date(2026, 12, 1)


def test_parse_text_rejects_html_error_page():
    from src.infrastructure.fuel_price.knoc import parse_response_text

    with pytest.raises(FuelPriceError):
        parse_response_text("인증키가 유효하지 않습니다")


@pytest.mark.asyncio
async def test_refresh_loop_survives_unexpected_errors():
    """파서 밖의 예상 못 한 오류가 나도 갱신 루프가 멈추지 않고 다음에 다시 받는다."""
    import asyncio

    clock = Clock()
    src = FakeSource(RuntimeError("boom"), _prices(1853.48, 1840.88))
    svc = FuelPriceService(src, DEFAULTS, clock, refresh_hours=1, retry_minutes=0)
    task = asyncio.create_task(svc.run_forever(check_seconds=0.01))
    try:
        for _ in range(100):
            await asyncio.sleep(0.01)
            if src.calls >= 2:
                break
    finally:
        task.cancel()
    assert src.calls >= 2
    assert svc.unit_prices() == {G: 1853.48, D: 1840.88}
