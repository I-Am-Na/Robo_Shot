from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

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

    @property
    def database_url(self) -> str:
        return (
            f"mysql+aiomysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"
        )


settings = Settings()
