"""PUT /car/{car_num}/pay: 결제 QR 제한시간(expires_at, epoch ms)이 지나면 410."""

import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core import dependencies
from src.domain.payment.exceptions import PaymentExpiredError
from src.presentation.api.v1.routers import car


class RecordingPay:
    def __init__(self):
        self.calls = []

    async def execute(self, car_num, fuel_type, amount, expires_at=None):
        self.calls.append(expires_at)
        if expires_at is not None and dependencies.now_local() > expires_at:
            raise PaymentExpiredError(car_num, expires_at)


def _client(uc):
    app = FastAPI()
    app.include_router(car.router)
    app.dependency_overrides[car.get_pay_use_case] = lambda: uc
    return TestClient(app)


def test_expired_qr_returns_410_and_valid_one_passes():
    uc = RecordingPay()
    c = _client(uc)
    now_ms = int(time.time() * 1000)

    ok = c.put("/car/11가1111/pay", json={"fuel_type": "휘발유", "amount": 50000, "expires_at": now_ms + 60_000})
    assert ok.status_code == 200 and ok.json()["success"] is True

    late = c.put("/car/11가1111/pay", json={"fuel_type": "휘발유", "amount": 50000, "expires_at": now_ms - 5_000})
    assert late.status_code == 410
    assert "결제 시간이 지났습니다" in late.json()["message"]

    # 예전 클라이언트(제한시간 없음)는 그대로 동작
    legacy = c.put("/car/11가1111/pay", json={"fuel_type": "휘발유", "amount": 50000})
    assert legacy.status_code == 200 and uc.calls[-1] is None
