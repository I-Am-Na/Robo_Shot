"""대시보드 '오늘 현황': 오늘 끝난 주유만 집계 (진행 중·취소·어제 기록 제외)."""

from datetime import datetime, timedelta

import pytest

from src.application.robot_action.use_cases import GetTodayStatsUseCase, summarize
from src.domain.robot_action.entities import RobotAction
from tests.test_visit_car_use_case import Clock, FakeUnitOfWork

NOW = datetime(2026, 12, 2, 14, 30)


def act(status, created, amount=None, liters=None):
    a = RobotAction(car_num="11가1111", line_num=1, fuel_type="휘발유", amount=50000, created_at=created)
    a.status, a.dispensed_amount, a.dispensed_liters = status, amount, liters
    return a


def test_summarize_counts_only_finished_and_partial_amounts():
    s = summarize([
        act("succeeded", NOW, 50000, 26.98),
        act("failed", NOW, 21300, 11.49),
        act("running", NOW, 10000, 5.4),
        act("canceled", NOW),
    ])
    assert (s.count, s.succeeded, s.failed, s.amount, s.liters) == (2, 1, 1, 71300, 38.47)
    assert s.fail_rate == 50.0


def test_empty_day_has_zero_rate():
    assert summarize([]).fail_rate == 0.0


@pytest.mark.asyncio
async def test_today_window_excludes_yesterday():
    uow = FakeUnitOfWork()
    for a in (
        act("succeeded", NOW - timedelta(hours=14), 30000, 16.19),  # 오늘 0:30
        act("succeeded", NOW - timedelta(days=1), 70000, 37.8),  # 어제
        act("succeeded", NOW, 50000, 26.98),
    ):
        await uow.robot_actions.add(a)
    s = await GetTodayStatsUseCase(uow, Clock(NOW)).execute()
    assert (s.count, s.amount, s.liters) == (2, 80000, 43.17)
