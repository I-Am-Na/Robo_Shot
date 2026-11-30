"""OpenAI 음성: STT(음성 → 글자), TTS(글자 → mp3).

같은 안내 문구는 반복되므로 TTS 결과를 메모리에 저장해 다시 쓴다 (요금·지연 줄이기).
"""

from collections import OrderedDict
from threading import Lock

from src.application.voice.ports import VoiceServiceError

# 주유소 주문에서 자주 나오는 말 (인식 정확도를 높이는 힌트)
STT_PROMPT = "주유소 음성 주문입니다. 휘발유, 경유, 만원, 리터, 네, 아니오, 취소."


class OpenAISpeech:
    def __init__(
        self,
        api_key: str,
        stt_model: str = "gpt-4o-mini-transcribe",
        tts_model: str = "gpt-4o-mini-tts",
        tts_voice: str = "coral",
        tts_instructions: str | None = None,
        timeout: float = 20.0,
        cache_size: int = 64,
    ):
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key, timeout=timeout)
        self._stt_model = stt_model
        self._tts_model = tts_model
        self._tts_voice = tts_voice
        self._tts_instructions = tts_instructions
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._cache_size = cache_size
        self._lock = Lock()

    def transcribe(self, audio: bytes, filename: str) -> str:
        try:
            result = self._client.audio.transcriptions.create(
                model=self._stt_model,
                file=(filename, audio),
                language="ko",
                prompt=STT_PROMPT,
            )
        except Exception as e:  # noqa: BLE001 - 바깥 서비스 오류를 한 종류로 알린다
            raise VoiceServiceError(f"음성 인식 실패: {e}") from e
        return getattr(result, "text", "") or ""

    def synthesize(self, text: str) -> bytes:
        with self._lock:
            if text in self._cache:
                self._cache.move_to_end(text)
                return self._cache[text]
        try:
            kwargs = {"model": self._tts_model, "voice": self._tts_voice, "input": text, "response_format": "mp3"}
            if self._tts_instructions and self._tts_model.startswith("gpt-"):
                kwargs["instructions"] = self._tts_instructions
            audio = self._client.audio.speech.create(**kwargs).read()
        except Exception as e:  # noqa: BLE001
            raise VoiceServiceError(f"음성 합성 실패: {e}") from e
        with self._lock:
            self._cache[text] = audio
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return audio
