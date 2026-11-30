"""팀 AI 에이전트(app/agent/robo_shot_agent)를 백엔드에서 쓰는 어댑터.

에이전트 코드는 app/agent 에 그대로 두고(팀이 계속 고칠 수 있게) 경로로 불러온다.
"""

import sys
from pathlib import Path
from typing import Any

from src.application.voice.ports import AgentStep, VoiceServiceError


def _load_agent_package(agent_dir: Path):
    if not (agent_dir / "robo_shot_agent").is_dir():
        raise VoiceServiceError(f"에이전트 폴더를 찾을 수 없습니다: {agent_dir}")
    path = str(agent_dir.resolve())
    if path not in sys.path:
        sys.path.insert(0, path)
    from robo_shot_agent.agent import FuelingOrderAgent
    from robo_shot_agent.llm import OpenAIOrderExtractor
    from robo_shot_agent.schemas import SessionState

    return FuelingOrderAgent, OpenAIOrderExtractor, SessionState


class TeamOrderAgent:
    def __init__(self, agent_dir: Path, api_key: str, model: str = "gpt-4o"):
        agent_cls, extractor_cls, state_cls = _load_agent_package(agent_dir)
        self._state_cls = state_cls
        self._agent = agent_cls(extractor_cls(model=model, api_key=api_key, dotenv_path=None))

    def start(self, car_num: str, saved_fuel_type: str | None) -> AgentStep:
        state = self._state_cls.start(car_num, saved_fuel_type)
        return AgentStep(reply_text=self._agent.initial_greeting(state), phase=state.phase, session=state)

    def turn(self, session: Any, user_text: str, fuel_prices: dict[str, int]) -> AgentStep:
        try:
            result = self._agent.process_turn(session, user_text, fuel_prices=fuel_prices)
        except Exception as e:  # noqa: BLE001
            raise VoiceServiceError(f"AI 에이전트 오류: {e}") from e
        order = result.confirmed_order
        return AgentStep(
            reply_text=result.reply_text,
            phase=result.phase,
            intent=result.intent,
            should_save_fuel_type=result.should_save_fuel_type,
            should_show_qr=result.should_show_qr,
            fuel_type=order.fuel_type if order else None,
            amount=order.amount if order else None,
            liters=order.liters if order else None,
            session=result.state,
        )
