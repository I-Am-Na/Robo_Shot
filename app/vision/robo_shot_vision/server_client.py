"""FastAPI 서버 호출. 표준 라이브러리(urllib)만 사용.

- 진입·재전송: PUT /car
- 이탈:        PUT /car/{car_num}/leave
"""

import json
import urllib.error
import urllib.parse
import urllib.request

from robo_shot_vision.stabilizer import Report


class ServerError(Exception):
    pass


class ServerClient:
    def __init__(self, base_url: str, timeout: float = 2.0):
        self._base = base_url.rstrip("/")
        self._timeout = timeout

    def send(self, report: Report) -> dict:
        """보고 종류에 맞는 API를 부른다."""
        if report.reason == "left":
            return self.leave(report.car_num)
        return self.visit(report)

    def visit(self, report: Report) -> dict:
        """PUT /car. 서버 응답(success, message, status)을 돌려준다."""
        body = {"car_num": report.car_num, "is_line": report.is_line, "line_num": report.line_num}
        return self._put("/car", body)

    def leave(self, car_num: str) -> dict:
        """PUT /car/{car_num}/leave. 응답 message: left | ignored(주유 중)"""
        return self._put(f"/car/{urllib.parse.quote(car_num)}/leave", None)

    def _put(self, path: str, body: dict | None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else b""
        req = urllib.request.Request(
            f"{self._base}{path}", data=data, headers={"Content-Type": "application/json"}, method="PUT"
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as res:
                result = json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                message = json.loads(e.read().decode("utf-8")).get("message", str(e))
            except (ValueError, AttributeError):
                message = str(e)
            raise ServerError(f"PUT {path} -> {e.code}: {message}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ServerError(f"PUT {path} 연결 실패: {e}") from e
        if not result.get("success"):
            raise ServerError(f"PUT {path} 실패: {result.get('message')}")
        return result
