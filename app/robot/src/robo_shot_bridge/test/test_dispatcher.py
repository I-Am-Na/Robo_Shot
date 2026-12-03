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


def _stop(s, stop_id, ok, now):
    t = s.on_call_sent("stop", stop_id, now)
    s.on_stop_result(t, stop_id, ok, now)


def _reset(s, reset_id, ok, now):
    """동작 노드 reset → (성공하면) 순서 노드 reset 까지."""
    t = s.on_call_sent("reset", reset_id, now)
    if s.on_reset_result(t, reset_id, ok):
        t = s.on_call_sent("fueling_reset", reset_id, now)
        assert s.on_fueling_reset_result(t, reset_id, True)


def test_stop_called_once_and_reset_when_server_says_so():
    s = StopControl()
    assert s.next_call(False, None, None, 0.0) is None  # 평소
    assert s.next_call(True, 7, None, 0.0) == "stop"
    t = s.on_call_sent("stop", 7, 0.0)
    assert s.holding
    assert s.next_call(True, 7, None, 0.1) is None  # 응답 기다리는 중
    s.on_stop_result(t, 7, True, 0.2)
    assert s.next_call(True, 7, None, 0.3) is None  # 같은 정지는 다시 부르지 않음
    assert s.holding  # 해제 전까지 새 주유 안 함

    assert s.next_call(False, None, 7, 5.0) == "reset"  # 관리자 해제 → 서버가 reset_id
    _reset(s, 7, True, 5.0)
    assert not s.holding
    assert s.next_call(False, None, None, 6.0) is None  # 서버가 reset 보고를 받음


def test_failed_stop_retries_after_delay():
    s = StopControl(retry_s=3.0)
    assert s.next_call(True, 1, None, 0.0) == "stop"
    _stop(s, 1, False, 0.5)
    assert s.next_call(True, 1, None, 1.0) is None  # 바로 다시 두드리지 않음
    assert s.next_call(True, 1, None, 3.6) == "stop"  # 3초 뒤 다시
    _stop(s, 1, True, 3.7)
    assert s.next_call(True, 1, None, 10.0) is None


def test_reset_survives_bridge_restart():
    """정지 후 브리지가 재시작되고 그동안 관리자가 해제해도, 서버의 reset_id 로 reset 을 이어서 한다."""
    restarted = StopControl()  # 기억이 모두 사라진 새 브리지
    assert restarted.next_call(False, None, 9, 0.0) == "reset"


def test_no_reset_without_server_request():
    """서버가 시키지 않으면 reset 하지 않는다 (손으로 부른 정지를 멋대로 풀지 않음)."""
    s = StopControl()
    _stop(s, 3, True, 0.0)
    assert s.next_call(False, None, None, 1.0) is None
    assert s.holding


def test_rejected_reset_is_retried_and_failed_ack_is_resent_without_resetting_again():
    s = StopControl()
    assert s.next_call(False, None, 4, 0.0) == "reset"
    _reset(s, 4, False, 0.0)  # 동작이 아직 안 끝나 거절
    assert s.next_call(False, None, 4, 0.5) == "reset"
    _reset(s, 4, True, 0.5)
    # 서버 보고가 실패해 서버가 아직 reset_id 를 주면: reset 은 다시 하지 않고 보고만
    assert s.next_call(False, None, 4, 1.0) == "reset_ack"


def test_new_stop_after_release_is_sent_again():
    s = StopControl()
    _stop(s, 1, True, 0.0)
    _reset(s, 1, True, 1.0)
    assert s.next_call(True, 2, None, 9.0) == "stop"


# --- 응답 없는 서비스 호출 (리뷰 지적) ---

def test_stop_call_without_response_times_out_and_is_retried():
    s = StopControl(retry_s=3.0, call_timeout_s=5.0)
    s.on_call_sent("stop", 1, 0.0)  # 응답이 영영 안 옴
    assert s.expire(4.9) is None
    assert s.next_call(True, 1, None, 4.9) is None  # 아직 기다리는 중
    assert s.expire(5.0) == ("stop", 1)  # 시간 초과 → 실패로 (브리지가 서버에 보고)
    assert not s.in_flight
    assert s.holding  # 정지를 보냈으므로 새 주유는 계속 막음
    assert s.next_call(True, 1, None, 6.0) is None  # 실패 뒤 retry_s 기다림
    assert s.next_call(True, 1, None, 8.1) == "stop"  # 다시 보냄


def test_reset_call_without_response_times_out_and_is_retried():
    s = StopControl(call_timeout_s=5.0)
    s.on_call_sent("reset", 4, 0.0)
    assert s.next_call(False, None, 4, 1.0) is None
    assert s.expire(5.5) == ("reset", 4)
    assert s.next_call(False, None, 4, 5.5) == "reset"  # 다음 polling 에 다시


def test_late_response_does_not_clear_newer_call_but_late_success_counts():
    s = StopControl(retry_s=0.0, call_timeout_s=5.0)
    old = s.on_call_sent("stop", 1, 0.0)
    assert s.expire(6.0) == ("stop", 1)
    new = s.on_call_sent("stop", 1, 6.0)  # 다시 보냄
    s.on_stop_result(old, 1, False, 6.5)  # 앞 호출의 늦은 실패: 무시
    assert s.in_flight  # 새 호출은 계속 진행 중
    s.on_stop_result(old, 1, True, 7.0)  # 앞 호출의 늦은 성공: 실제로 멈췄으므로 반영
    assert s.confirmed_id == 1 and s.in_flight
    s.on_stop_result(new, 1, True, 7.1)
    assert not s.in_flight
    assert s.next_call(True, 1, None, 8.0) is None


# --- 정지 결과 보고 재시도 (리뷰 지적) ---

def test_unsent_confirmation_is_resent_without_calling_stop_service_again():
    s = StopControl()
    _stop(s, 5, True, 0.0)
    s.keep_ack(5, True, "로봇 move_stop 응답 확인")  # 보고가 연결 오류로 실패한 상황
    for t in (0.5, 1.0, 1.5):
        assert s.next_call(True, 5, None, t) == "stop_ack"  # 정지 서비스는 다시 안 부르고 보고만
    s.ack_done(5)  # 보고 성공
    assert s.pending_ack is None
    assert s.next_call(True, 5, None, 2.0) is None


def test_unsent_ack_is_dropped_when_server_no_longer_asks_for_that_stop():
    s = StopControl()
    _stop(s, 5, True, 0.0)
    s.keep_ack(5, True, "ok")
    assert s.next_call(False, None, 5, 1.0) == "reset"  # 해제됨 → 보고는 버리고 reset 으로
    assert s.pending_ack is None

    s2 = StopControl()
    _stop(s2, 5, True, 0.0)
    s2.keep_ack(5, True, "ok")
    assert s2.next_call(True, 6, None, 1.0) == "stop"  # 새 정지가 오면 예전 보고는 버리고 새 정지를
    assert s2.pending_ack is None


def test_unsent_failure_ack_is_resent_until_delivered_then_stop_is_called_again():
    s = StopControl(retry_s=3.0)
    _stop(s, 1, False, 0.0)
    s.keep_ack(1, False, "정지 서비스가 없습니다")
    assert s.next_call(True, 1, None, 1.0) == "stop_ack"  # 재시도 전까지는 실패 보고만 다시
    assert s.next_call(True, 1, None, 3.5) == "stop_ack"
    s.ack_done(1)
    assert s.next_call(True, 1, None, 3.6) == "stop"


def test_ack_done_for_other_stop_keeps_pending():
    s = StopControl()
    s.keep_ack(5, True, "ok")
    s.ack_done(4)
    assert s.pending_ack == (5, True, "ok")


def test_robot_blocked_stops_new_goals_until_cleared():
    d = Dispatcher()
    task = RobotTask(start=True, car_num="11가1111", line_num=1, fuel_type="휘발유", amount=50000)
    d.robot_blocked = True  # 로봇이 고장·정지 상태
    assert d.next_goal(task) is None
    d.robot_blocked = False  # 관리자 해제 후
    assert d.next_goal(task) == task


def test_complete_refused_frees_dispatcher_for_next_car():
    d = Dispatcher()
    d.on_goal_sent("11가1111")
    d.on_fueling_finished("11가1111", success=True)
    assert d.busy  # 완료 보고 대기
    d.on_complete_refused("11가1111")  # 서버가 404/409: 다시 보내도 같은 답
    assert not d.busy
    nxt = RobotTask(start=True, car_num="22나2222", line_num=2, fuel_type="경유", amount=30000)
    assert d.next_goal(nxt) == nxt


def test_pending_reject_kept_until_saved():
    d = Dispatcher()
    d.keep_reject("12가3456", 7)
    assert d.pending_rejects == {"12가3456": 7}
    assert not d.busy  # 거절 기록 재전송은 주유 진행을 막지 않는다
    d.reject_saved("12가3456")
    assert d.pending_rejects == {}


# --- 두 노드 reset (리뷰 지적) ---

def test_fueling_reset_failure_keeps_release_pending_and_retries_only_fueling_reset():
    s = StopControl()
    _stop(s, 4, True, 0.0)
    t = s.on_call_sent("reset", 4, 1.0)
    assert s.on_reset_result(t, 4, True)  # 동작 노드 풀림 → 순서 노드로
    t = s.on_call_sent("fueling_reset", 4, 1.0)
    assert not s.on_fueling_reset_result(t, 4, False)  # 순서 노드 실패
    assert s.holding  # 아직 해제 아님: 새 주유 안 함, 서버 보고 안 함
    assert s.next_call(False, None, 4, 1.5) == "fueling_reset"  # 순서 노드만 다시
    t = s.on_call_sent("fueling_reset", 4, 1.5)
    assert s.on_fueling_reset_result(t, 4, True)
    assert not s.holding
    assert s.next_call(False, None, 4, 2.0) == "reset_ack"


def test_late_reset_success_after_timeout_does_not_trigger_fueling_reset():
    s = StopControl(call_timeout_s=5.0)
    _stop(s, 4, True, 0.0)
    old = s.on_call_sent("reset", 4, 1.0)
    assert s.expire(6.5) == ("reset", 4)
    new = s.on_call_sent("reset", 4, 6.5)  # 다시 보냄
    assert not s.on_reset_result(old, 4, True)  # 늦은 성공: 순서 노드 reset 을 부르지 않음
    assert s.in_flight and s.holding and s.motion_reset_id is None
    assert s.on_reset_result(new, 4, True)  # 지금 호출의 성공만 이어서 진행


def test_fueling_reset_timeout_is_retried():
    s = StopControl(call_timeout_s=5.0)
    t = s.on_call_sent("reset", 4, 0.0)
    assert s.on_reset_result(t, 4, True)
    s.on_call_sent("fueling_reset", 4, 0.0)
    assert s.expire(5.5) == ("fueling_reset", 4)
    assert s.next_call(False, None, 4, 5.5) == "fueling_reset"
