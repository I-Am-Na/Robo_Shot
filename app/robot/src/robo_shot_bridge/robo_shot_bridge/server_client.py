"""FastAPI 서버 HTTP 클라이언트. 표준 라이브러리(urllib)만 사용한다."""

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class RobotTask:
    """GET /robot/task 응답."""

    start: bool
    car_num: str | None = None
    line_num: int | None = None
    fuel_type: str | None = None
    amount: int | None = None
    unit_price: float | None = None  # 모의 주유 단가(원/L). 서버 설정값
    stop: bool = False  # 화면 긴급 정지 중 (start 는 false)
    stop_id: int | None = None
    reset_id: int | None = None  # 관리자가 해제한 정지: /robo_shot/robot/reset 후 보고 (그 전까지 start=false)


class ServerError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status  # HTTP 상태 코드 (연결 실패면 None)


class ServerClient:
    def __init__(self, base_url: str, timeout: float = 2.0):
        self._base = base_url.rstrip("/")
        self._timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(f"{self._base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as res:
                result = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                message = json.loads(e.read().decode("utf-8")).get("message", str(e))
            except (ValueError, AttributeError):
                message = str(e)
            raise ServerError(f"{method} {path} -> {e.code}: {message}", status=e.code) from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ServerError(f"{method} {path} 연결 실패: {e}") from e
        if not result.get("success"):
            raise ServerError(f"{method} {path} 실패: {result.get('message')}")
        return result

    def get_task(self) -> RobotTask:
        """결제가 끝나 주유를 시작해야 하는 차량이 있으면 start=True."""
        body = self._request("GET", "/robot/task")
        return RobotTask(
            start=bool(body.get("start")),
            car_num=body.get("car_num"),
            line_num=body.get("line_num"),
            fuel_type=body.get("fuel_type"),
            amount=body.get("amount"),
            unit_price=body.get("unit_price"),
            stop=bool(body.get("stop")),
            stop_id=body.get("stop_id"),
            reset_id=body.get("reset_id"),
        )

    def complete(self, car_num: str) -> str | None:
        """주유 완료 보고. 이어서 ready가 된 다음 차량번호를 돌려준다."""
        body = self._request("PUT", f"/car/{urllib.parse.quote(car_num)}/complete")
        return body.get("next_car_num")

    def ack_stop(self, stop_id: int, stopped: bool, message: str | None) -> None:
        """긴급 정지 결과 보고: /robo_shot/robot/stop 서비스의 success·message 그대로."""
        self._request("PUT", f"/robot/stop/{int(stop_id)}/ack", {"stopped": stopped, "message": (message or "")[:255]})

    def report_reset_timeout(self, stop_id: int) -> None:
        self._request("PUT", f"/robot/stop/{int(stop_id)}/reset?success=false", {})

    def ack_reset(self, stop_id: int) -> None:
        """해제 후 /robo_shot/robot/reset 을 마쳤다고 보고 → 서버가 다시 주유를 내준다."""
        self._request("PUT", f"/robot/stop/{int(stop_id)}/reset", {})

    # --- 로봇 실행 기록 (robot_action) ---

    def create_action(self, task: RobotTask) -> int:
        """주유 goal을 보낼 때 기록 생성. 기록 id를 돌려준다."""
        body = self._request("POST", "/robot/actions", {
            "car_num": task.car_num,
            "line_num": task.line_num,
            "fuel_type": task.fuel_type,
            "amount": task.amount,
        })
        return int(body["action"]["id"])

    def update_action(
        self,
        action_id: int,
        status: str,
        step: str | None = None,
        step_index: int | None = None,
        step_count: int | None = None,
        message: str | None = None,
        dispensed_amount: int | None = None,
        dispensed_liters: float | None = None,
    ) -> None:
        """status: running | succeeded | failed | canceled | rejected"""
        payload = {"status": status}
        for key, value in (("step", step), ("step_index", step_index), ("step_count", step_count),
                           ("message", message), ("dispensed_amount", dispensed_amount),
                           ("dispensed_liters", dispensed_liters)):
            if value is not None:
                payload[key] = value
        self._request("PUT", f"/robot/actions/{action_id}", payload)
