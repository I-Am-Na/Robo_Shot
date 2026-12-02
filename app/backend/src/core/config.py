from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]  # app/backend


class Settings(BaseSettings):
    # 설정 파일은 app/backend/.env 하나 (실행 위치와 상관없이 같은 파일을 읽는다)
    model_config = SettingsConfigDict(env_file=str(_BACKEND_DIR / ".env"), extra="ignore")

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_user: str = "robo"
    db_password: str = "robo"
    db_name: str = "robo_shot"
    timezone: str = "Asia/Seoul"

    # 주유를 마친(done) 차량이 빠져나가는 동안 다시 감지돼도 이 시간(초) 동안은 대기열에 다시 넣지 않는다.
    done_redetect_window_seconds: int = 120

    # 로봇 연결: 로봇 PC가 GET /robot/task 를 이 시간(초)보다 오래 부르지 않으면 대시보드에 '로봇 연결 끊김'
    robot_link_timeout_seconds: float = 3.0

    # 개발용 API(POST /dev/reset: 테스트 데이터 초기화·삭제). 실제 운영에서는 .env에 ENABLE_DEV_TOOLS=false
    enable_dev_tools: bool = True

    # 모의 주유 단가(원/L). 리터 = 결제 금액 / 단가. 한국석유공사 전국 평균 판매가를 fuel_price_refresh_hours 마다 받아 쓰고,
    # 키가 없거나 한 번도 받지 못했을 때만 아래 기본 단가를 쓴다.
    mock_unit_price_gasoline: float = 1700.0
    mock_unit_price_diesel: float = 1600.0
    # 한국석유공사 전국 주유소 평균가격 API 인증키. .env: OIL_INFO_API_KEY=... (팀 공용 이름) 또는 KNOC_API_KEY=...
    knoc_api_key: str | None = Field(default=None, validation_alias=AliasChoices("OIL_INFO_API_KEY", "KNOC_API_KEY"))
    knoc_base_url: str = "https://www.opinet.co.kr/api"
    fuel_price_refresh_hours: float = 1.0  # 실시간 유가: 1시간마다 갱신

    # AI 음성 주문 (OpenAI STT·TTS + 주문 대화 에이전트 domain/voice). 키가 없으면 키오스크는 브라우저 음성을 쓴다.
    openai_api_key: str | None = None  # app/backend/.env: OPENAI_API_KEY=...
    voice_enabled: bool = True
    # 듣기(STT)·읽기(TTS)를 어디서 할지: browser(키오스크 브라우저 내장 음성) | openai
    # 지금 테스트 단계: 둘 다 browser, 주문 이해만 주문 대화 에이전트(gpt-4o)
    voice_stt_provider: str = "browser"
    voice_tts_provider: str = "browser"
    voice_stt_model: str = "gpt-4o-mini-transcribe"
    voice_tts_model: str = "gpt-4o-mini-tts"
    voice_tts_voice: str = "coral"
    voice_tts_instructions: str = "주유소 안내 방송처럼 차분하고 또렷한 한국어로, 조금 천천히 말하세요."
    agent_model: str = "gpt-4o"

    # 상황 인식 맞춤형 광고 추천 (Open-Meteo + multilingual-e5-small + ChromaDB + gpt-4o)
    openai_model: str = Field(
        default="gpt-4o",
        validation_alias=AliasChoices("OPENAI_MODEL", "AGENT_MODEL"),
    )
    ad_enabled: bool = True
    ad_preload_embedder: bool = True
    ad_embedding_model: str = "intfloat/multilingual-e5-small"
    ad_chroma_dir: str = str(_BACKEND_DIR / "data" / "chroma_ads")
    ad_chroma_collection: str = "robo_shot_ads"
    ad_weather_latitude: float = 37.5665
    ad_weather_longitude: float = 126.9780
    ad_weather_cache_ttl_seconds: int = 3600
    ad_weather_timeout_seconds: float = 2.5
    ad_weather_default_temp_c: float = 20.0
    ad_weather_default_label: str = "맑음"
    ad_analysis_timeout_seconds: float = 10.0
    ad_tts_timeout_seconds: float = 4.0
    ad_image_max_width: int = 640
    ad_static_dir: str = str(_BACKEND_DIR / "static")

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
