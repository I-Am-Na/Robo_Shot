"""로봇 연결 상태: GET /robot/task 호출이 '살아 있음' 신호."""

from datetime import datetime, timedelta

from src.application.robot_link.heartbeat import RobotHeartbeat

T0 = datetime(2026, 12, 2, 10, 0, 0)


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


def test_never_seen_is_not_connected():
    s = RobotHeartbeat(Clock(), timeout_s=3).status()
    assert (s.connected, s.last_seen_at, s.seconds_since) == (False, None, None)


def test_connected_until_timeout_then_lost():
    clock = Clock()
    hb = RobotHeartbeat(clock, timeout_s=3)
    hb.beat()
    clock.now = T0 + timedelta(seconds=2.5)
    s = hb.status()
    assert s.connected and s.seconds_since == 2.5 and s.last_seen_at == T0

    clock.now = T0 + timedelta(seconds=3.2)
    s = hb.status()
    assert not s.connected and s.seconds_since == 3.2

    hb.beat()  # 다시 폴링하면 곧바로 연결
    assert hb.status().connected


def test_robot_task_poll_marks_link():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from src.core import dependencies
    from src.presentation.api.v1.routers import robot

    app = FastAPI()  # 광고 의존성(Pillow·torch) 없이: 로봇 라우터만
    app.include_router(robot.router)

    clock = Clock()
    hb = RobotHeartbeat(clock, timeout_s=3)

    class FailingUseCase:
        async def execute(self):
            raise RuntimeError("db down")

    app.dependency_overrides[dependencies.get_robot_heartbeat] = lambda: hb
    app.dependency_overrides[dependencies.get_robot_task_use_case] = lambda: FailingUseCase()
    try:
        c = TestClient(app, raise_server_exceptions=False)
        assert c.get("/robot/link").json()["message"] == "never"
        assert c.get("/robot/task").status_code == 500  # DB가 실패해도
        body = c.get("/robot/link").json()
        assert body["connected"] is True and body["message"] == "connected"  # 로봇은 살아 있음
        clock.now = T0 + timedelta(seconds=10)
        body = c.get("/robot/link").json()
        assert body["connected"] is False and body["message"] == "lost" and body["seconds_since"] == 10.0
    finally:
        app.dependency_overrides.clear()
