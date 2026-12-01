"""한국석유공사_전국 주유소 평균가격 오픈 API.

공공데이터포털 https://www.data.go.kr/data/15150932/openapi.do 에 '제공형태: LINK'로 등록된 API로,
실제 호출은 한국석유공사 서버(www.opinet.co.kr)로 간다. 인증키는 그 페이지의 활용신청으로 받는다 (app/backend/.env 의 KNOC_API_KEY).

  GET {base_url}/avgAllPrice.do?out=json&certkey={인증키}   (명세: https://www.opinet.co.kr/user/custapi/openApiInfoDtl.do?apiId=4)
  → JSON {"RESULT": {"OIL": [{"TRADE_DT": "20261201", "PRODCD": "B027", "PRODNM": "보통휘발유", "PRICE": "1650.12", ...}]}}
  → (out=xml 또는 기본) <RESULT><OIL><TRADE_DT>20261201</TRADE_DT><PRODCD>B027</PRODCD>...<PRICE>1650.12</PRICE></OIL>...</RESULT>

제품 코드: B027 보통휘발유 → 휘발유, D047 자동차용경유 → 경유.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime

from src.application.fuel_price.ports import FetchedPrices, FuelPriceError
from src.domain.car.value_objects import FuelType

PRODUCT_CODES = {"B027": FuelType.GASOLINE, "D047": FuelType.DIESEL}


def parse_avg_all_price(body: dict) -> FetchedPrices:
    """avgAllPrice 응답 → 휘발유·경유 평균가. 둘 중 하나라도 없으면 FuelPriceError."""
    try:
        rows = body["RESULT"]["OIL"]
    except (KeyError, TypeError) as e:
        raise FuelPriceError(f"한국석유공사 응답 형식이 다릅니다: {str(body)[:200]}") from e
    # 형식이 틀리면 모두 FuelPriceError 로: 서비스가 지금 가격을 유지하고 다시 시도한다
    if not isinstance(rows, list):
        raise FuelPriceError(f"한국석유공사 응답의 OIL이 목록이 아닙니다: {str(rows)[:200]}")

    prices: dict[FuelType, float] = {}
    trade_date: date | None = None
    for row in rows:
        if not isinstance(row, dict):
            raise FuelPriceError(f"한국석유공사 응답의 OIL 항목 형식이 다릅니다: {str(row)[:200]}")
        fuel = PRODUCT_CODES.get(str(row.get("PRODCD", "")).strip())
        if fuel is None:
            continue
        try:
            price = float(str(row["PRICE"]).replace(",", ""))
        except (KeyError, ValueError) as e:
            raise FuelPriceError(f"한국석유공사 가격 값이 잘못됐습니다: {row}") from e
        if price <= 0:
            raise FuelPriceError(f"한국석유공사 가격이 0 이하입니다: {row}")
        prices[fuel] = round(price, 2)
        if trade_date is None and row.get("TRADE_DT"):
            try:
                trade_date = datetime.strptime(str(row["TRADE_DT"]), "%Y%m%d").date()
            except ValueError:
                pass

    missing = [f.value for f in PRODUCT_CODES.values() if f not in prices]
    if missing:
        raise FuelPriceError(f"한국석유공사 응답에 {', '.join(missing)} 가격이 없습니다.")
    return FetchedPrices(prices=prices, trade_date=trade_date)


class KnocPriceSource:
    name = "knoc"

    def __init__(self, api_key: str, base_url: str = "https://www.opinet.co.kr/api", timeout: float = 10.0):
        if not api_key:
            raise ValueError("KNOC_API_KEY가 없습니다.")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    def fetch(self) -> FetchedPrices:
        query = urllib.parse.urlencode({"out": "json", "certkey": self._api_key})
        url = f"{self._base_url}/avgAllPrice.do?{query}"
        try:
            with urllib.request.urlopen(url, timeout=self._timeout) as res:
                text = res.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            raise FuelPriceError(f"한국석유공사 HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise FuelPriceError(f"한국석유공사에 연결할 수 없습니다: {getattr(e, 'reason', e)}") from e
        return parse_response_text(text)


def parse_response_text(text: str) -> FetchedPrices:
    """응답 본문(JSON 또는 XML) → 평균가. 포털 등록 형식이 XML이라 둘 다 받는다."""
    body = text.strip()
    if body.startswith("<"):
        return parse_avg_all_price(_xml_to_body(body))
    try:
        return parse_avg_all_price(json.loads(body))
    except json.JSONDecodeError as e:
        raise FuelPriceError(f"한국석유공사 응답을 읽을 수 없습니다 (인증키 확인): {body[:120]}") from e


def _xml_to_body(text: str) -> dict:
    """<RESULT><OIL>...</OIL>...</RESULT> → JSON 응답과 같은 dict 모양."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise FuelPriceError(f"한국석유공사 XML 응답 형식 오류: {text[:120]}") from e
    result = root if root.tag == "RESULT" else root.find(".//RESULT")
    if result is None:
        raise FuelPriceError(f"한국석유공사 응답에 RESULT가 없습니다: {text[:120]}")
    oils = [{child.tag: (child.text or "").strip() for child in oil} for oil in result.iter("OIL")]
    return {"RESULT": {"OIL": oils}}
