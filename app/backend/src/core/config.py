from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_APP_DIR = Path(__file__).resolve().parents[3]  # app/


class Settings(BaseSettings):
    # 뒤에 있는 파일이 우선: app/agent/.env (팀 에이전트의 OPENAI_API_KEY) → app/backend/.env
    model_config = SettingsConfigDict(
        env_file=(str(_APP_DIR / "agent" / ".env"), str(_APP_DIR / "backend" / ".env")),
        extra="ignore",
    )

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = "robo"
    db_password: str = "robo"
    db_name: str = "robo_shot"
    timezone: str = "Asia/Seoul"

    # 주유를 마친(done) 차량이 빠져나가는 동안 다시 감지돼도 이 시간(초) 동안은 대기열에 다시 넣지 않는다.
    done_redetect_window_seconds: int = 120

    # 개발용 API(POST /dev/reset: 테스트 데이터 초기화·삭제). 실제 운영에서는 .env에 ENABLE_DEV_TOOLS=false
    enable_dev_tools: bool = True

    # 모의 주유 단가(원/L). 리터 = 결제 금액 / 단가 로 화면에 보여줄 '모의' 값이며 실제 가격이 아니다.
    mock_unit_price_gasoline: float = 1700.0
    mock_unit_price_diesel: float = 1600.0

    # AI 음성 주문 (OpenAI STT·TTS + 팀 AI 에이전트 app/agent). 키가 없으면 키오스크는 브라우저 음성을 쓴다.
    openai_api_key: str | None = None  # .env: OPENAI_API_KEY=...
    voice_enabled: bool = True
    # 듣기(STT)·읽기(TTS)를 어디서 할지: browser(키오스크 브라우저 내장 음성) | openai
    # 지금 테스트 단계: 둘 다 browser, 주문 이해만 팀 AI 에이전트(gpt-4o)
    voice_stt_provider: str = "browser"
    voice_tts_provider: str = "browser"
    voice_stt_model: str = "gpt-4o-mini-transcribe"
    voice_tts_model: str = "gpt-4o-mini-tts"
    voice_tts_voice: str = "coral"
    voice_tts_instructions: str = "주유소 안내 방송처럼 차분하고 또렷한 한국어로, 조금 천천히 말하세요."
    agent_model: str = "gpt-4o"
    agent_dir: str = str(_APP_DIR / "agent")  # app/agent

    @property
    def voice_ready(self) -> bool:
        return self.voice_enabled and bool(self.openai_api_key)

    @property
    def database_url(self) -> str:
        return (
            f"mysql+aiomysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )


settings = Settings()
