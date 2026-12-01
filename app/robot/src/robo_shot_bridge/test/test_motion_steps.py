import pytest

from robo_shot_bridge.motion_steps import (
    CAP, EMPTY, NOZZLE, STEP_BY_KEY, STEP_COUNT, STEPS, MotionState, OrderError, dispense_at,
)


def test_eleven_steps_in_order():
    assert STEP_COUNT == 11
    assert [s.index for s in STEPS] == list(range(1, 12))
    assert STEPS[5].key == "dispense"
    assert STEP_BY_KEY["pump_fuel"].ros_name == "/robo_shot/arm/pump_fuel"
    assert STEP_BY_KEY["dispense"].ros_name == "/robo_shot/dispense"


def test_full_sequence_passes_order_check_and_sets_flags():
    st = MotionState()
    holdings = []
    for step in STEPS:
        st.check(step)
        st.finish(step)
        holdings.append(st.holding)
    assert holdings == [EMPTY, CAP, EMPTY, NOZZLE, NOZZLE, NOZZLE, EMPTY, CAP, EMPTY, EMPTY, EMPTY]
    assert st.nozzle_returned and st.port_closed


@pytest.mark.parametrize("first, then", [
    ("cover_open", "pump_pick"),  # 캡 보관 전에 노즐 집기
    ("cover_open", "cap_close"),  # 캡을 들지 않고 닫기
])
def test_wrong_order_is_rejected(first, then):
    st = MotionState()
    st.check(STEP_BY_KEY[first])
    st.finish(STEP_BY_KEY[first])
    with pytest.raises(OrderError):
        st.check(STEP_BY_KEY[then])


def test_cannot_pick_nozzle_while_holding_cap():
    st = MotionState()
    for key in ("cover_open", "cap_open"):
        st.finish(STEP_BY_KEY[key])
    with pytest.raises(OrderError, match="그리퍼"):
        st.check(STEP_BY_KEY["pump_pick"])


def test_new_cycle_clears_done_and_reset_empties_hand():
    st = MotionState()
    for s in STEPS:
        st.finish(s)
    st.finish(STEP_BY_KEY["cover_open"])
    assert st.done == {"cover_open"}
    st.holding = NOZZLE
    st.reset()
    assert (st.holding, st.done) == (EMPTY, set())


def test_dispense_rises_and_stops_exactly_at_amount():
    # 50,000원 / 1,700원/L = 29.41L, 2L/s → 약 14.7초
    assert dispense_at(0, 2.0, 50000, 1700) == (0, 0.0, False)
    amount, liters, done = dispense_at(5, 2.0, 50000, 1700)
    assert (amount, liters, done) == (17000, 10.0, False)
    assert dispense_at(30, 2.0, 50000, 1700) == (50000, 29.41, True)


def test_dispense_rejects_bad_values():
    with pytest.raises(ValueError):
        dispense_at(1, 2.0, 50000, 0)


def test_after_full_cycle_closed_cover_blocks_cap_open():
    """11단계를 끝내면 커버가 닫혔으므로 캡 열기를 바로 하면 안 된다 (CodeRabbit 리뷰)."""
    st = MotionState()
    for step in STEPS:
        st.check(step)
        st.finish(step)
    with pytest.raises(OrderError, match="커버 열기"):
        st.check(STEP_BY_KEY["cap_open"])
    with pytest.raises(OrderError):
        st.check(STEP_BY_KEY["pump_fuel"])
    # 다음 주유는 커버 열기부터 정상 진행
    for step in STEPS:
        st.check(step)
        st.finish(step)


def test_reverse_motions_clear_what_they_undo():
    st = MotionState()
    for key in ("cover_open", "cap_open", "cap_store", "pump_pick", "pump_fuel", "dispense", "pump_place"):
        st.finish(STEP_BY_KEY[key])
    with pytest.raises(OrderError):  # 노즐을 반납했으니 다시 주유(dispense)할 수 없음
        st.check(STEP_BY_KEY["dispense"])
    for key in ("cap_pick", "cap_close"):
        st.finish(STEP_BY_KEY[key])
    assert "cap_open" not in st.done and "cap_store" not in st.done
    assert st.nozzle_returned
    st.finish(STEP_BY_KEY["cover_close"])
    assert st.port_closed and st.nozzle_returned
