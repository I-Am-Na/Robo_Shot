"""발화 분석기 인터페이스 (구현은 infrastructure/voice/openai_order_extractor.py).

domain/car/repositories.py 처럼 도메인은 약속만 정하고, 어떤 LLM을 쓸지는 바깥 계층이 정한다.
테스트에서는 미리 정한 OrderExtraction 을 돌려주는 가짜 구현을 넣는다.
"""

from typing import Any, Protocol

from src.domain.voice.value_objects import OrderExtraction


class OrderExtractor(Protocol):
    """프롬프트 입력 dict를 받아 OrderExtraction 을 돌려준다."""

    def extract(self, prompt_inputs: dict[str, Any]) -> OrderExtraction: ...
