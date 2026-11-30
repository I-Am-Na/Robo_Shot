"""AI 음성 주문 흐름 (OpenAI·에이전트는 가짜로 바꿔 키·네트워크 없이 검증)."""

import base64

import pytest

from src.application.voice.ports import AgentStep, VoiceServiceError
from src.application.voice.use_cases import VoiceOrderService, VoiceSessions
from src.domain.car.exceptions import CarNotReadyError
from src.domain.car.value_objects import FuelType
from tests.test_visit_car_use_case import Station


class FakeSpeech:
    def __init__(self, heard=(), fail_tts=False):
        self.heard = list(heard)
        self.spoken: list[str] = []
        self.fail_tts = fail_tts

    def transcribe(self, audio: bytes, filename: str) -> str:
        assert audio and filename.endswith(".webm")
        return self.heard.pop(0)

    def synthesize(self, text: str) -> bytes:
        if self.fail_tts:
            raise VoiceServiceError("tts down")
        self.spoken.append(text)
        return b"mp3:" + text.encode()


class FakeAgent:
    """'휘발유 5만원' → 복창, '네' → 확정, '취소' → 취소."""

    def start(self, car_num, saved_fuel_type):
        greeting = "금액을 말씀해주세요." if saved_fuel_type else "유종과 금액을 말씀해주세요."
        return AgentStep(reply_text=greeting, phase="collecting", session={"turns": 0, "saved": saved_fuel_type})

    def turn(self, session, user_text, fuel_prices):
        s = {**session, "turns": session["turns"] + 1}
        if "취소" in user_text:
            return AgentStep(reply_text="취소했습니다.", phase="canceled", intent="cancel", session=s)
        if user_text == "네":
            return AgentStep(reply_text="결제해 주세요.", phase="confirmed", intent="confirm",
                             should_save_fuel_type=True, should_show_qr=True,
                             fuel_type="휘발유", amount=50000, session=s)
        assert fuel_prices["휘발유"] > 0
        return AgentStep(reply_text="휘발유 50,000원 맞으신가요?", phase="confirming", intent="order", session=s)


def service(st: Station, speech: FakeSpeech, sessions: VoiceSessions | None = None):
    return VoiceOrderService(st.uow, speech, speech, FakeAgent(), sessions or VoiceSessions(),
                             {"휘발유": 1700, "경유": 1600})


@pytest.mark.asyncio
async def test_start_reads_greeting_and_returns_mp3():
    st = Station()
    await st.visit("12가3456")
    sp = FakeSpeech()
    r = await service(st, sp).start("12가3456")
    assert (r.reply_text, r.phase) == ("유종과 금액을 말씀해주세요.", "collecting")
    assert base64.b64decode(r.audio_b64) == "mp3:유종과 금액을 말씀해주세요.".encode()


@pytest.mark.asyncio
async def test_order_confirm_saves_fuel_only_after_yes_and_shows_qr():
    st = Station()
    await st.visit("12가3456")
    sp = FakeSpeech(heard=["휘발유 오만원", "네"])
    svc = service(st, sp)
    await svc.start("12가3456")

    r1 = await svc.turn("12가3456", b"audio1", "speech.webm")
    assert (r1.transcript, r1.phase, r1.should_show_qr) == ("휘발유 오만원", "confirming", False)
    assert st.uow.cars.items["12가3456"].fuel_type is None  # 복창 단계에서는 저장하지 않음

    r2 = await svc.turn("12가3456", b"audio2", "speech.webm")
    assert (r2.phase, r2.should_show_qr, r2.fuel_type, r2.amount) == ("confirmed", True, "휘발유", 50000)
    assert st.uow.cars.items["12가3456"].fuel_type is FuelType.GASOLINE


@pytest.mark.asyncio
async def test_session_is_kept_between_requests_and_dropped_when_finished():
    st = Station()
    await st.visit("12가3456")
    sessions = VoiceSessions()
    await service(st, FakeSpeech(), sessions).start("12가3456")
    await service(st, FakeSpeech(heard=["휘발유 오만원"]), sessions).turn("12가3456", b"a", "speech.webm")
    assert sessions.get("12가3456")["turns"] == 1  # 다음 요청(새 서비스 객체)에서도 이어짐
    await service(st, FakeSpeech(heard=["취소할게요"]), sessions).turn("12가3456", b"a", "speech.webm")
    assert sessions.get("12가3456") is None


@pytest.mark.asyncio
async def test_turn_without_start_begins_a_session():
    st = Station()
    await st.visit("12가3456")
    r = await service(st, FakeSpeech(heard=["휘발유 오만원"])).turn("12가3456", b"a", "speech.webm")
    assert r.phase == "confirming"


@pytest.mark.asyncio
async def test_only_ready_car_can_talk():
    st = Station()
    await st.visit("11가1111")
    await st.visit("22나2222", line_num=2)  # waiting
    with pytest.raises(CarNotReadyError):
        await service(st, FakeSpeech()).start("22나2222")


@pytest.mark.asyncio
async def test_tts_failure_keeps_conversation_going():
    st = Station()
    await st.visit("12가3456")
    r = await service(st, FakeSpeech(fail_tts=True)).start("12가3456")
    assert (r.reply_text, r.audio_b64) == ("유종과 금액을 말씀해주세요.", None)


@pytest.mark.asyncio
async def test_browser_voice_mode_returns_text_only_and_accepts_browser_transcript():
    st = Station()
    await st.visit("12가3456")
    sp = FakeSpeech()
    svc = VoiceOrderService(st.uow, sp, sp, FakeAgent(), VoiceSessions(), {"휘발유": 1700, "경유": 1600},
                            server_tts=False)
    r = await svc.start("12가3456")
    assert (r.reply_text, r.audio_b64) == ("유종과 금액을 말씀해주세요.", None)  # 키오스크가 브라우저로 읽음
    r = await svc.turn("12가3456", None, "speech.webm", text="휘발유 오만원")  # 브라우저가 인식한 글자
    assert (r.transcript, r.phase) == ("휘발유 오만원", "confirming")
    assert sp.spoken == []  # 서버 TTS를 부르지 않음
