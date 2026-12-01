import asyncio
import contextlib
from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from src.core.config import settings
from src.core.dependencies import (
    fuel_prices,
    get_ad_recommendation_service,
    preload_ad_embedder,
)
from src.infrastructure.db.migrations import add_missing_columns
from src.infrastructure.db.models import Base
from src.infrastructure.db.session import engine
from src.presentation.api.v1.routers import ad, alert, car, dev, fuel_price, robot, robot_stop, voice

logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        added = await conn.run_sync(add_missing_columns)
        if added:
            logger.info("DB 열 추가: %s", ", ".join(added))

    if settings.ad_enabled and settings.ad_preload_embedder:
        try:
            await asyncio.to_thread(preload_ad_embedder)
            logger.info("광고 임베딩 모델 선로딩 완료: %s", settings.ad_embedding_model)
        except Exception as exc:  # noqa: BLE001 - 임베딩 모델 선로딩 실패가 서버 기동을 막지 않는다
            logger.warning("광고 임베딩 모델 선로딩 건너뜀: %s", exc)

    # 주유 단가: 시작하자마자 한 번 받고, 이후 1시간마다 갱신 (실패해도 서버는 기본 단가로 동작)
    price_task = asyncio.create_task(fuel_prices.run_forever())
    yield
    price_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await price_task
    await get_ad_recommendation_service().shutdown()
    await engine.dispose()


app = FastAPI(title="Robo Shot API", lifespan=lifespan)

static_dir = Path(settings.ad_static_dir)
if static_dir.is_dir():
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    message = "; ".join(
        f"{'.'.join(str(p) for p in err['loc'] if p != 'body')}: {err['msg']}" for err in exc.errors()
    )
    return JSONResponse(status_code=422, content={"success": False, "message": message})


app.include_router(car.router)
app.include_router(robot.router)
app.include_router(dev.router)
app.include_router(voice.router)
app.include_router(fuel_price.router)
app.include_router(alert.router)
app.include_router(robot_stop.router)
app.include_router(ad.router)
