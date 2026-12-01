import asyncio
import contextlib
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

import logging

from src.core.dependencies import fuel_prices
from src.infrastructure.db.migrations import add_missing_columns, ensure_active_locks
from src.infrastructure.db.models import Base
from src.infrastructure.db.session import engine
from src.presentation.api.v1.routers import alert, car, dev, fuel_price, robot, robot_stop, voice


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        added = await conn.run_sync(add_missing_columns)
        added += await conn.run_sync(ensure_active_locks)  # 동시 요청에도 진행 중 1건 (DB 고유 제약)
        if added:
            logging.getLogger(__name__).info("DB 열 추가: %s", ", ".join(added))
    # 주유 단가: 시작하자마자 한 번 받고, 이후 1시간마다 갱신 (실패해도 서버는 기본 단가로 동작)
    price_task = asyncio.create_task(fuel_prices.run_forever())
    yield
    price_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await price_task
    await engine.dispose()


app = FastAPI(title="Robo Shot API", lifespan=lifespan)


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
