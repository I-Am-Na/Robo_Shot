import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from robo_shot_vision.server_client import ServerClient, ServerError
from robo_shot_vision.stabilizer import Report


class FakeServer(BaseHTTPRequestHandler):
    calls: list = []

    def do_PUT(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8")
        body = json.loads(raw) if raw else None
        FakeServer.calls.append((self.path, body))
        if self.path.endswith("/leave"):
            code, res = 200, {"success": True, "message": "left", "status": "left", "next_car_num": None}
        elif body["line_num"] == 3:
            code, res = 422, {"success": False, "message": "line_num: Input should be 1 or 2"}
        else:
            code, res = 200, {"success": True, "message": "created", "status": "ready"}
        data = json.dumps(res).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def client():
    FakeServer.calls = []
    httpd = HTTPServer(("127.0.0.1", 0), FakeServer)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield ServerClient(f"http://127.0.0.1:{httpd.server_port}")
    httpd.shutdown()


def test_visit_sends_put_car(client):
    res = client.visit(Report("12가3456", 1, True, "new"))
    assert res["status"] == "ready"
    assert FakeServer.calls == [("/car", {"car_num": "12가3456", "is_line": True, "line_num": 1})]


def test_visit_error_message(client):
    with pytest.raises(ServerError, match="Input should be 1 or 2"):
        client.visit(Report("12가3456", 3, True, "new"))


def test_visit_connection_error():
    with pytest.raises(ServerError, match="연결 실패"):
        ServerClient("http://127.0.0.1:1", timeout=0.5).visit(Report("12가3456", 1, True, "new"))


def test_send_left_calls_leave_endpoint(client):
    res = client.send(Report("12가3456", 1, False, "left"))
    assert res["message"] == "left"
    path, body = FakeServer.calls[-1]
    assert path == "/car/12%EA%B0%803456/leave"  # 한글 번호판은 URL 인코딩
    assert body is None


def test_send_new_calls_put_car(client):
    client.send(Report("12가3456", 1, True, "new"))
    assert FakeServer.calls[-1] == ("/car", {"car_num": "12가3456", "is_line": True, "line_num": 1})


def test_visit_sends_snapshot_and_car_bbox(client):
    import base64

    jpg = b"\xff\xd8fake-jpeg\xff\xd9"
    client.visit(Report("12가3456", 1, True, "new", bbox=(10.4, -2.0, 300.6, 200.0), snapshot=jpg))
    path, body = FakeServer.calls[0]
    assert path == "/car"
    assert base64.b64decode(body["snapshot_b64"]) == jpg
    assert body["car_bbox"] == [10, 0, 301, 200]


def test_visit_without_snapshot_sends_no_image_fields(client):
    client.visit(Report("12가3456", 1, False, "new", bbox=(1, 2, 3, 4)))
    assert "snapshot_b64" not in FakeServer.calls[0][1] and "car_bbox" not in FakeServer.calls[0][1]
