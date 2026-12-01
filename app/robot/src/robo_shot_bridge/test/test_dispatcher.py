from robo_shot_bridge.dispatcher import Dispatcher
from robo_shot_bridge.server_client import RobotTask

PAID = RobotTask(start=True, car_num="11가1111", line_num=1, fuel_type="휘발유", amount=50000)
NO_TASK = RobotTask(start=False)


def test_starts_when_paid_car_and_idle():
    d = Dispatcher()
    assert d.next_goal(NO_TASK) is None
    assert d.next_goal(PAID) == PAID


def test_does_not_start_same_car_twice_while_fueling():
    d = Dispatcher()
    d.on_goal_sent(PAID.car_num)
    assert d.next_goal(PAID) is None  # 서버는 완료 전까지 같은 차를 계속 내려준다


def test_waits_for_complete_report_before_next_goal():
    d = Dispatcher()
    d.on_goal_sent(PAID.car_num)
    d.on_fueling_finished(PAID.car_num, success=True)
    assert d.pending_complete == PAID.car_num
    other = RobotTask(start=True, car_num="22나2222", line_num=2, fuel_type="경유", amount=30000)
    assert d.next_goal(other) is None
    d.on_complete_reported(PAID.car_num)
    assert d.next_goal(other) == other


def test_rejected_goal_is_retried_next_poll():
    d = Dispatcher()
    d.on_goal_sent(PAID.car_num)
    d.on_goal_rejected(PAID.car_num)
    assert d.next_goal(PAID) == PAID


def test_failed_car_is_not_restarted_automatically():
    d = Dispatcher()
    d.on_goal_sent(PAID.car_num)
    d.on_fueling_finished(PAID.car_num, success=False)
    assert d.pending_complete is None
    assert d.next_goal(PAID) is None
    d.clear_failed(PAID.car_num)
    assert d.next_goal(PAID) == PAID


def test_invalid_task_is_ignored():
    d = Dispatcher()
    assert d.next_goal(RobotTask(start=True, car_num="11가1111", line_num=3, fuel_type="휘발유", amount=1)) is None
    assert d.next_goal(RobotTask(start=True, car_num="11가1111", line_num=1, fuel_type="휘발유", amount=0)) is None


def test_failed_result_does_not_overwrite_progress_with_zero():
    from robo_shot_bridge.dispatcher import result_amounts

    assert result_amounts(False, 0, 0.0) == {}  # 빈 결과: 서버의 마지막 진행값 유지
    assert result_amounts(False, 23877, 14.05) == {"dispensed_amount": 23877, "dispensed_liters": 14.05}
    assert result_amounts(True, 50000, 29.41) == {"dispensed_amount": 50000, "dispensed_liters": 29.41}


# --- 화면 긴급 정지 (StopControl) ---

from robo_shot_bridge.dispatcher import StopControl  # noqa: E402


def test_stop_called_once_and_reset_after_release():
    s = StopControl()
    assert s.next_call(False, None, 0.0) is None  # 평소
    assert s.next_call(True, 7, 0.0) == "stop"
    s.on_call_sent()
    assert s.holding
    assert s.next_call(True, 7, 0.1) is None  # 응답 기다리는 중
    s.on_stop_result(7, True, 0.2)
    assert s.next_call(True, 7, 0.3) is None  # 같은 정지는 다시 부르지 않음
    assert s.holding  # 해제 전까지 새 주유 안 함

    assert s.next_call(False, None, 5.0) == "reset"  # 관리자가 해제
    s.on_call_sent()
    s.on_reset_result(True)
    assert not s.holding
    assert s.next_call(False, None, 6.0) is None


def test_failed_stop_retries_after_delay():
    s = StopControl(retry_s=3.0)
    assert s.next_call(True, 1, 0.0) == "stop"
    s.on_call_sent()
    s.on_stop_result(1, False, 0.5)
    assert s.next_call(True, 1, 1.0) is None  # 바로 다시 두드리지 않음
    assert s.next_call(True, 1, 3.6) == "stop"  # 3초 뒤 다시
    s.on_call_sent()
    s.on_stop_result(1, True, 3.7)
    assert s.next_call(True, 1, 10.0) is None


def test_reset_rejected_is_retried_and_no_reset_if_never_stopped():
    s = StopControl()
    assert s.next_call(False, None, 0.0) is None  # 정지를 보낸 적 없으면 reset 도 안 함
    s.on_call_sent()
    s.on_stop_result(3, True, 0.0)
    assert s.next_call(False, None, 1.0) == "reset"
    s.on_call_sent()
    s.on_reset_result(False)  # 동작이 아직 안 끝남
    assert s.holding
    assert s.next_call(False, None, 1.5) == "reset"


def test_new_stop_after_release_is_sent_again():
    s = StopControl()
    s.on_call_sent()
    s.on_stop_result(1, True, 0.0)
    s.on_call_sent()
    s.on_reset_result(True)
    assert s.next_call(True, 2, 9.0) == "stop"
