from datetime import datetime


class PaymentExpiredError(Exception):
    """결제 QR의 제한시간이 지났다. 키오스크는 이미 주문 화면으로 돌아갔으므로 예전 주문으로 결제하면 안 된다."""

    def __init__(self, car_num: str, expires_at: datetime):
        super().__init__(f"결제 시간이 지났습니다 ({car_num}, {expires_at:%H:%M:%S} 까지). 키오스크에서 다시 주문해 주세요.")
        self.car_num = car_num
        self.expires_at = expires_at
