import logging
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from src.application.dev.use_cases import ResetDataUseCase
from src.core.config import settings
from src.core.dependencies import get_reset_data_use_case

logger = logging.getLogger(__name__)

router = APIRouter(tags=["dev"])


class ResetRequest(BaseModel):
    scope: Literal["status", "all"] = Field(..., description="status: 상태만 초기화 / all: 테스트 데이터 전체 삭제")


class ResetResponse(BaseModel):
    success: bool
    message: str
    cars: int = 0
    payments: int = 0
    robot_actions: int = 0
    robot_action_logs: int = 0
    alerts: int = 0
    robot_stops: int = 0


@router.post("/dev/reset", response_model=ResetResponse)
async def reset_data(body: ResetRequest, use_case: ResetDataUseCase = Depends(get_reset_data_use_case)):
    """개발용: 대시보드 [설정] 메뉴의 상태 초기화 / 전체 삭제. ENABLE_DEV_TOOLS=false 면 막힌다."""
    if not settings.enable_dev_tools:
        return JSONResponse(status_code=403, content={"success": False, "message": "dev tools disabled"})
    try:
        result = await use_case.execute(body.scope)
    except Exception as exc:
        logger.exception("POST /dev/reset failed")
        return JSONResponse(status_code=500, content={"success": False, "message": str(exc)})
    logger.warning("dev reset scope=%s cars=%s payments=%s robot_actions=%s",
                   result.scope, result.cars, result.payments, result.robot_actions)
    return ResetResponse(success=True, message=f"reset {result.scope}", cars=result.cars,
                         payments=result.payments, robot_actions=result.robot_actions,
                         robot_action_logs=result.robot_action_logs, alerts=result.alerts,
                         robot_stops=result.robot_stops)
