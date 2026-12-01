"""AI 음성 주문.

키오스크가 녹음한 음성 → STT → 주문 대화 에이전트(주문 이해·복창·네/아니오) → TTS 음성으로 돌려준다.
고객이 '네'로 확정했을 때만(에이전트의 should_save_fuel_type) 유종을 DB에 저장한다.
대화 상태는 차량별로 서버 메모리에 둔다 (uvicorn 워커 1개 기준).
"""

import asyncio
import base64

from pydantic import BaseModel

from src.application.unit_of_work import UnitOfWork
from src.application.voice.ports import (
    AgentStep,
    ConversationAgent,
    SpeechToText,
    TextToSpeech,
    VoiceServiceError,
)
from src.domain.car.exceptions import CarNotFoundError, CarNotReadyError
from src.domain.car.value_objects import STATUS_READY, FuelType

FINISHED_PHASES = ("confirmed", "canceled")


class VoiceReply(BaseModel):
    reply_text: str
    audio_b64: str | None = None  # mp3. TTS 실패 시 None (화면 문구는 그대로 보여준다)
    phase: str
    intent: str | None = None
    transcript: str | None = None
    should_show_qr: bool = False
    fuel_type: str | None = None
    amount: int | None = None
    liters: float | None = None


class VoiceSessions:
    """차량별 대화 상태 (메모리)."""

    def __init__(self) -> None:
        self._items: dict[str, object] = {}

    def get(self, car_num: str):
        return self._items.get(car_num)

    def put(self, car_num: str, session) -> None:
        self._items[car_num] = session

    def drop(self, car_num: str) -> None:
        self._items.pop(car_num, None)


class VoiceOrderService:
    def __init__(
        self,
        uow: UnitOfWork,
        stt: SpeechToText,
        tts: TextToSpeech,
        agent: ConversationAgent,
        sessions: VoiceSessions,
        fuel_prices: dict[str, int],
        server_tts: bool = True,
    ):
        self._uow = uow
        self._stt = stt
        self._tts = tts
        self._agent = agent
        self._sessions = sessions
        self._prices = fuel_prices
        self._server_tts = server_tts  # False면 글자만 돌려주고 키오스크 브라우저가 읽는다

    async def start(self, car_num: str) -> VoiceReply:
        """주문 대화 시작: 첫 안내 멘트 (재방문이면 유종 질문 생략)."""
        car = await self._ready_car(car_num)
        step = await asyncio.to_thread(
            self._agent.start, car_num, car.fuel_type.value if car.fuel_type else None
        )
        self._sessions.put(car_num, step.session)
        return await self._reply(step)

    async def turn(self, car_num: str, audio: bytes | None, filename: str, text: str | None = None) -> VoiceReply:
        """고객 발화 1번 처리. 녹음(audio)을 주면 서버가 인식하고, 브라우저가 인식한 글자(text)를 줘도 된다."""
        car = await self._ready_car(car_num)
        session = self._sessions.get(car_num)
        if session is None:
            started = await asyncio.to_thread(
                self._agent.start, car_num, car.fuel_type.value if car.fuel_type else None
            )
            session = started.session

        if text is None:
            if not audio:
                raise VoiceServiceError("녹음(audio) 또는 인식한 글자(text)가 필요합니다.")
            text = await asyncio.to_thread(self._stt.transcribe, audio, filename)
        text = text.strip()
        step = await asyncio.to_thread(self._agent.turn, session, text, self._prices)

        if step.should_save_fuel_type and step.fuel_type:
            try:
                car.order_fuel_type(FuelType(step.fuel_type))
                await self._uow.cars.save(car)
                await self._uow.commit()
            except Exception:
                await self._uow.rollback()
                raise

        if step.phase in FINISHED_PHASES:
            self._sessions.drop(car_num)
        else:
            self._sessions.put(car_num, step.session)
        return await self._reply(step, transcript=text)

    def reset(self, car_num: str) -> None:
        """주문 바꾸기·차량 변경: 대화를 처음부터."""
        self._sessions.drop(car_num)

    async def speak(self, text: str) -> str:
        """안내 문구 → mp3 base64."""
        audio = await asyncio.to_thread(self._tts.synthesize, text)
        return base64.b64encode(audio).decode("ascii")

    # --- 내부 ---

    async def _ready_car(self, car_num: str):
        car = await self._uow.cars.find_by_car_num(car_num)
        if car is None:
            raise CarNotFoundError(car_num)
        if car.status != STATUS_READY:
            self._sessions.drop(car_num)
            raise CarNotReadyError(car_num, car.status)
        return car

    async def _reply(self, step: AgentStep, transcript: str | None = None) -> VoiceReply:
        audio_b64 = None  # None이면 키오스크가 브라우저 음성으로 reply_text 를 읽는다
        if self._server_tts:
            try:
                audio_b64 = await self.speak(step.reply_text)
            except VoiceServiceError:
                audio_b64 = None  # 서버 음성이 실패해도 대화는 이어간다
        return VoiceReply(
            reply_text=step.reply_text,
            audio_b64=audio_b64,
            phase=step.phase,
            intent=step.intent,
            transcript=transcript,
            should_show_qr=step.should_show_qr,
            fuel_type=step.fuel_type if step.should_show_qr else None,
            amount=step.amount if step.should_show_qr else None,
            liters=step.liters if step.should_show_qr else None,
        )
