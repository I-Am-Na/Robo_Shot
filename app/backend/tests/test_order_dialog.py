"""주문 대화(domain OrderDialog) 단위 테스트 (가짜 LLM, API 키 불필요). 예전 app/agent/tests/test_agent.py."""

from __future__ import annotations

from typing import Any

import pytest

from src.application.voice.order_agent import DialogOrderAgent
from src.application.voice.ports import VoiceServiceError
from src.domain.voice.order_dialog import OrderDialog
from src.domain.voice.value_objects import OrderExtraction, SessionState


class FakeExtractor:
    """사전에 지정한 OrderExtraction 시퀀스를 순서대로 반환하는 테스트용 추출기."""

    def __init__(self, responses: list[OrderExtraction]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def extract(self, prompt_inputs: dict[str, Any]) -> OrderExtraction:
        self.calls.append(prompt_inputs)
        return self._responses.pop(0)


def test_new_car_single_turn_order_requires_confirmation_before_save():
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", fuel_type="휘발유", amount=50000),
            OrderExtraction(intent="confirm"),
        ]
    )
    dialog = OrderDialog(extractor=extractor)
    state = SessionState.start(car_num="12가3456", saved_fuel_type=None)

    assert "유종" in dialog.initial_greeting(state)

    # 1턴: 주문 발화 -> 복창 확인 대기 (아직 저장/QR 금지)
    r1 = dialog.process_turn(state, "휘발유 5만원 넣어주세요")
    assert r1.phase == "confirming"
    assert r1.should_save_fuel_type is False
    assert r1.should_show_qr is False
    assert r1.confirmed_order is None
    assert "휘발유" in r1.reply_text and "50,000원" in r1.reply_text

    # 2턴: '네' 승인 -> 유종 저장 & QR 표시
    r2 = dialog.process_turn(r1.state, "네 맞아요")
    assert r2.phase == "confirmed"
    assert r2.should_save_fuel_type is True
    assert r2.should_show_qr is True
    assert r2.confirmed_order is not None
    assert r2.confirmed_order.fuel_type == "휘발유"
    assert r2.confirmed_order.amount == 50000


def test_new_car_multiturn_slot_filling():
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", fuel_type="경유"),
            OrderExtraction(intent="order", amount=30000),
            OrderExtraction(intent="confirm"),
        ]
    )
    dialog = OrderDialog(extractor=extractor)
    state = SessionState.start(car_num="34나5678")

    r1 = dialog.process_turn(state, "경유요")
    assert r1.phase == "collecting"
    assert r1.draft.fuel_type == "경유"
    assert "금액" in r1.reply_text or "용량" in r1.reply_text

    r2 = dialog.process_turn(r1.state, "3만원 넣어주세요")
    assert r2.phase == "confirming"
    assert "경유" in r2.reply_text and "30,000원" in r2.reply_text

    r3 = dialog.process_turn(r2.state, "네")
    assert r3.phase == "confirmed"
    assert r3.confirmed_order is not None
    assert r3.confirmed_order.fuel_type == "경유"
    assert r3.confirmed_order.amount == 30000


def test_revisit_car_skips_fuel_question_but_includes_fuel_in_confirmation():
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", amount=50000),
            OrderExtraction(intent="confirm"),
        ]
    )
    dialog = OrderDialog(extractor=extractor)
    state = SessionState.start(car_num="11가1111", saved_fuel_type="휘발유")

    # 재방문 첫 인사는 유종 질문 생략
    greeting = dialog.initial_greeting(state)
    assert "유종" not in greeting
    assert "금액" in greeting

    # 금액만 발화해도 저장된 휘발유를 포함해 복창
    r1 = dialog.process_turn(state, "5만원 넣어주세요")
    assert r1.phase == "confirming"
    assert "휘발유" in r1.reply_text and "50,000원" in r1.reply_text
    assert r1.should_save_fuel_type is False

    r2 = dialog.process_turn(r1.state, "네")
    assert r2.phase == "confirmed"
    assert r2.confirmed_order is not None
    assert r2.confirmed_order.fuel_type == "휘발유"
    assert r2.confirmed_order.amount == 50000


def test_revisit_car_corrects_fuel_type_on_misrecognition():
    """번호판 오인식으로 잘못된 유종(휘발유)이 불렸을 때 '아니오 경유요'로 정정."""
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", amount=50000),
            OrderExtraction(intent="modify", fuel_type="경유"),
            OrderExtraction(intent="confirm"),
        ]
    )
    dialog = OrderDialog(extractor=extractor)
    state = SessionState.start(car_num="11가1111", saved_fuel_type="휘발유")

    r1 = dialog.process_turn(state, "5만원요")
    assert r1.phase == "confirming"
    assert "휘발유" in r1.reply_text

    r2 = dialog.process_turn(r1.state, "아니오 경유요")
    assert r2.phase == "confirming"
    assert "경유" in r2.reply_text and "50,000원" in r2.reply_text
    assert r2.should_save_fuel_type is False

    r3 = dialog.process_turn(r2.state, "네 맞아요")
    assert r3.phase == "confirmed"
    assert r3.confirmed_order is not None
    assert r3.confirmed_order.fuel_type == "경유"
    assert r3.confirmed_order.amount == 50000


def test_liters_order_converts_amount_with_injected_fuel_prices():
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", liters=20.0),
            OrderExtraction(intent="confirm"),
        ]
    )
    dialog = OrderDialog(extractor=extractor)
    state = SessionState.start(car_num="55다5555", saved_fuel_type="경유")

    r1 = dialog.process_turn(state, "20리터 넣어주세요", fuel_prices={"휘발유": 1700, "경유": 1500})
    assert r1.phase == "confirming"
    assert r1.draft.liters == 20.0
    assert r1.draft.amount == 30000
    assert "경유" in r1.reply_text and "20리터" in r1.reply_text and "30,000원" in r1.reply_text

    r2 = dialog.process_turn(r1.state, "네", fuel_prices={"휘발유": 1700, "경유": 1500})
    assert r2.phase == "confirmed"
    assert r2.confirmed_order is not None
    assert r2.confirmed_order.amount == 30000
    assert r2.confirmed_order.liters == 20.0


def test_deny_without_correction_returns_to_collecting():
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", fuel_type="휘발유", amount=50000),
            OrderExtraction(intent="deny"),
            OrderExtraction(intent="order", fuel_type="경유", amount=40000),
        ]
    )
    dialog = OrderDialog(extractor=extractor)
    state = SessionState.start(car_num="77라7777")

    r1 = dialog.process_turn(state, "휘발유 5만원")
    assert r1.phase == "confirming"

    r2 = dialog.process_turn(r1.state, "아니오 다시 할게요")
    assert r2.phase == "collecting"
    assert r2.draft.fuel_type is None
    assert r2.draft.amount is None

    r3 = dialog.process_turn(r2.state, "경유 4만원")
    assert r3.phase == "confirming"
    assert "경유" in r3.reply_text and "40,000원" in r3.reply_text


def test_cancel_and_unsupported_fuel_and_retry_limit():
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="unsupported", unsupported_fuel="고급유"),
            OrderExtraction(intent="unclear"),
            OrderExtraction(intent="unclear"),
            OrderExtraction(intent="unclear"),
            OrderExtraction(intent="cancel"),
        ]
    )
    dialog = OrderDialog(extractor=extractor, max_retries=3)
    state = SessionState.start(car_num="88마8888")

    r1 = dialog.process_turn(state, "고급유 5만원")
    assert r1.phase == "collecting"
    assert "고급유" in r1.reply_text and "지원하지 않습니다" in r1.reply_text

    r2 = dialog.process_turn(r1.state, "음...")
    r3 = dialog.process_turn(r2.state, "어...")
    r4 = dialog.process_turn(r3.state, "저기...")
    assert r4.state.retry_count == 3
    assert "화면에서 입력" in r4.reply_text

    r5 = dialog.process_turn(r4.state, "그냥 취소할게요")
    assert r5.phase == "canceled"
    assert r5.should_show_qr is False
    assert r5.should_save_fuel_type is False


def test_validation_error_during_confirming_resets_state_phase_and_blocks_confirm():
    """confirming 중 금액/용량 검증 실패 시 state.phase도 collecting으로 내려가 새 복창 없이는 확정 불가."""
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", fuel_type="휘발유", amount=50000),
            OrderExtraction(intent="modify", fuel_type="경유", amount=0),
            OrderExtraction(intent="confirm"),
            OrderExtraction(intent="modify", liters=0.0),
            OrderExtraction(intent="modify", liters=100000.0),
            OrderExtraction(intent="order", amount=30000),
            OrderExtraction(intent="confirm"),
        ]
    )
    dialog = OrderDialog(extractor=extractor)
    state = SessionState.start(car_num="99바9999")

    # 1) 휘발유 50,000원 복창 진입
    r1 = dialog.process_turn(state, "휘발유 5만원")
    assert r1.phase == "confirming"
    assert r1.state.phase == "confirming"

    # 2) 금액 범위 오류 (amount=0) -> result.phase, state.phase 모두 collecting
    r2 = dialog.process_turn(r1.state, "경유 0원")
    assert r2.phase == "collecting"
    assert r2.state.phase == "collecting"

    # 3) 직후 confirm이 와도 새 복창 없이는 절대 확정되면 안 됨
    r3 = dialog.process_turn(r2.state, "네")
    assert r3.phase == "collecting"
    assert r3.state.phase == "collecting"
    assert r3.should_save_fuel_type is False
    assert r3.should_show_qr is False
    assert r3.confirmed_order is None

    # 4) 리터 <= 0 오류 -> state.phase == collecting 유지
    r4 = dialog.process_turn(r3.state, "0리터")
    assert r4.phase == "collecting"
    assert r4.state.phase == "collecting"

    # 5) 리터 환산 금액 범위 초과 오류 -> state.phase == collecting 유지
    r5 = dialog.process_turn(r4.state, "10만리터")
    assert r5.phase == "collecting"
    assert r5.state.phase == "collecting"

    # 6) 정상 금액 입력 -> 새 복창(confirming) -> confirm 시 비로소 확정
    r6 = dialog.process_turn(r5.state, "3만원")
    assert r6.phase == "confirming"
    assert r6.state.phase == "confirming"
    assert "경유" in r6.reply_text and "30,000원" in r6.reply_text

    r7 = dialog.process_turn(r6.state, "네")
    assert r7.phase == "confirmed"
    assert r7.should_save_fuel_type is True
    assert r7.should_show_qr is True
    assert r7.confirmed_order is not None
    assert r7.confirmed_order.fuel_type == "경유"
    assert r7.confirmed_order.amount == 30000


# --- application 어댑터 (VoiceOrderService 가 쓰는 ConversationAgent) ---


def test_dialog_order_agent_maps_confirmed_order_to_agent_step():
    extractor = FakeExtractor(
        [
            OrderExtraction(intent="order", fuel_type="휘발유", amount=50000),
            OrderExtraction(intent="confirm"),
        ]
    )
    agent = DialogOrderAgent(OrderDialog(extractor=extractor))

    started = agent.start("12가3456", None)
    assert started.phase == "collecting"
    assert "유종" in started.reply_text

    s1 = agent.turn(started.session, "휘발유 5만원", {"휘발유": 1700, "경유": 1600})
    assert s1.phase == "confirming"
    assert s1.should_show_qr is False and s1.fuel_type is None

    s2 = agent.turn(s1.session, "네", {"휘발유": 1700, "경유": 1600})
    assert s2.phase == "confirmed"
    assert s2.should_save_fuel_type is True and s2.should_show_qr is True
    assert (s2.fuel_type, s2.amount) == ("휘발유", 50000)


def test_dialog_order_agent_wraps_llm_errors():
    class BrokenExtractor:
        def extract(self, prompt_inputs):
            raise RuntimeError("network down")

    agent = DialogOrderAgent(OrderDialog(extractor=BrokenExtractor()))
    started = agent.start("12가3456", None)
    with pytest.raises(VoiceServiceError):
        agent.turn(started.session, "휘발유 5만원", {"휘발유": 1700, "경유": 1600})
