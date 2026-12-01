"""발화 분석기 구현: LangChain ChatOpenAI(gpt-4o) + with_structured_output.

domain/voice/extractor.OrderExtractor 를 구현한다. API 키는 core/config(app/backend/.env)에서 받는다.
"""

from typing import Any

from src.domain.voice.value_objects import OrderExtraction
from src.infrastructure.voice.order_prompts import build_order_prompt


class OpenAIOrderExtractor:
    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o",
        temperature: float = 0.0,
        timeout: float = 15.0,
    ) -> None:
        if not api_key:
            raise ValueError("OPENAI_API_KEY가 설정되지 않았습니다 (app/backend/.env 확인).")

        from langchain_openai import ChatOpenAI

        self._llm = ChatOpenAI(model=model, temperature=temperature, api_key=api_key, timeout=timeout)
        self._chain = build_order_prompt() | self._llm.with_structured_output(OrderExtraction)

    def extract(self, prompt_inputs: dict[str, Any]) -> OrderExtraction:
        result = self._chain.invoke(prompt_inputs)
        if isinstance(result, OrderExtraction):
            return result
        return OrderExtraction.model_validate(result)
