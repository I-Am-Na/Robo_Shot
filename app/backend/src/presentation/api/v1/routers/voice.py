"""AI 음성 주문 API: 키오스크가 녹음한 음성 → OpenAI STT → 주문 대화 에이전트 → OpenAI TTS.

키오스크는 GET /voice/status 가 enabled=true 일 때만 이 API를 쓰고, 아니면 브라우저 음성을 쓴다.
"""

import base64
import binascii
import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.application.voice.ports import VoiceServiceError
from src.application.voice.use_cases import VoiceOrderService, VoiceReply
from src.core.config import settings
from src.core.dependencies import get_voice_order_service, voice_unavailable_reason
from src.domain.car.exceptions import CarNotFoundError, CarNotReadyError
from src.presentation.api.v1.schemas import (
    VoiceReplyResponse,
    VoiceStartRequest,
    VoiceStatusResponse,
    VoiceTtsRequest,
    VoiceTtsResponse,
    VoiceTurnRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["voice"])

_EXT = {"audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "mp4", "audio/mpeg": "mp3", "audio/wav": "wav"}


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"success": False, "message": message})


def _unavailable() -> JSONResponse:
    return _error(503, voice_unavailable_reason() or "AI 음성을 쓸 수 없습니다.")


def _ok(reply: VoiceReply, message: str) -> VoiceReplyResponse:
    return VoiceReplyResponse(success=True, message=message, **reply.model_dump())


async def _guard(call):
    """공통 오류 처리."""
    try:
        return await call()
    except CarNotFoundError as e:
        return _error(404, str(e))
    except CarNotReadyError as e:
        return _error(409, str(e))
    except VoiceServiceError as e:
        logger.warning("voice failed: %s", e)
        return _error(502, str(e))
    except Exception as e:  # noqa: BLE001
        logger.exception("voice failed")
        return _error(500, str(e))


@router.get("/voice/status", response_model=VoiceStatusResponse)
async def voice_status():
    """서버 음성(OpenAI + AI 에이전트)을 쓸 수 있는지."""
    reason = voice_unavailable_reason()
    return VoiceStatusResponse(
        success=True,
        message=reason or "ready",
        enabled=reason is None,
        stt=settings.voice_stt_provider,
        tts=settings.voice_tts_provider,
    )


@router.post("/voice/session/start", response_model=VoiceReplyResponse)
async def voice_start(body: VoiceStartRequest, service: VoiceOrderService | None = Depends(get_voice_order_service)):
    """주문 대화 시작: 첫 안내 멘트(글자 + mp3). 주유 준비(ready) 차량만."""
    if service is None:
        return _unavailable()

    async def run():
        return _ok(await service.start(body.car_num), "started")

    return await _guard(run)


@router.post("/voice/session/turn", response_model=VoiceReplyResponse)
async def voice_turn(body: VoiceTurnRequest, service: VoiceOrderService | None = Depends(get_voice_order_service)):
    """고객 발화 1번: 녹음(base64) → 인식 → 에이전트 → 응답 음성.
    should_show_qr=true 이면 고객이 '네'로 확정한 것: 유종은 이미 저장됐고, 화면은 결제 QR로 넘어간다."""
    if service is None:
        return _unavailable()
    audio = None
    if body.text is None:
        try:
            audio = base64.b64decode(body.audio_b64 or "", validate=True)
        except (binascii.Error, ValueError):
            return _error(422, "audio_b64 가 올바른 base64 가 아닙니다.")
    filename = "speech." + _EXT.get(body.mime_type.split(";")[0].strip(), "webm")

    async def run():
        reply = await service.turn(body.car_num, audio, filename, text=body.text)
        logger.info("voice turn car=%s heard=%r phase=%s", body.car_num, reply.transcript, reply.phase)
        return _ok(reply, "ok")

    return await _guard(run)


@router.post("/voice/session/reset", response_model=VoiceReplyResponse)
async def voice_reset(body: VoiceStartRequest, service: VoiceOrderService | None = Depends(get_voice_order_service)):
    """주문 바꾸기: 대화를 처음부터."""
    if service is None:
        return _unavailable()
    service.reset(body.car_num)
    return VoiceReplyResponse(success=True, message="reset")


@router.post("/voice/tts", response_model=VoiceTtsResponse)
async def voice_tts(body: VoiceTtsRequest, service: VoiceOrderService | None = Depends(get_voice_order_service)):
    """안내 문구 → mp3 (결제·완료·대기 안내 등). 같은 문구는 서버가 저장해 둔 음성을 쓴다."""
    if service is None:
        return _unavailable()
    if settings.voice_tts_provider != "openai":
        return VoiceTtsResponse(success=True, message="tts=browser", audio_b64=None)

    async def run():
        return VoiceTtsResponse(success=True, message="ok", audio_b64=await service.speak(body.text))

    return await _guard(run)
