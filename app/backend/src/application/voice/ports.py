"""음성 주문에 필요한 바깥 기능의 약속 (구현은 infrastructure/voice).

- SpeechToText : 음성 → 글자 (OpenAI STT)
- TextToSpeech : 글자 → 음성 (OpenAI TTS)
- ConversationAgent : 주문 이해·복창·네/아니오 확인 (application/voice/order_agent.DialogOrderAgent)

테스트에서는 가짜 구현을 넣어 API 키·네트워크 없이 흐름을 검증한다.
"""

from typing import Any, Protocol

from pydantic import BaseModel


class VoiceServiceError(Exception):
    """STT·TTS·에이전트 호출 실패 (키 없음, 네트워크, 응답 오류)."""


class AgentStep(BaseModel):
    """에이전트 1턴 결과 (에이전트 패키지 타입과 분리)."""

    reply_text: str
    phase: str  # collecting | confirming | confirmed | canceled
    intent: str | None = None
    should_save_fuel_type: bool = False
    should_show_qr: bool = False
    fuel_type: str | None = None  # 확정 주문 (should_show_qr=True 일 때)
    amount: int | None = None
    liters: float | None = None
    session: Any = None  # 다음 턴에 그대로 넘길 대화 상태


class SpeechToText(Protocol):
    def transcribe(self, audio: bytes, filename: str) -> str: ...


class TextToSpeech(Protocol):
    def synthesize(self, text: str) -> bytes:
        """mp3 바이트"""
        ...


class ConversationAgent(Protocol):
    def start(self, car_num: str, saved_fuel_type: str | None) -> AgentStep: ...

    def turn(self, session: Any, user_text: str, fuel_prices: dict[str, int]) -> AgentStep: ...
