"""화면 긴급 정지 API.

  POST /robot/stop               키오스크 [긴급 정지] (이미 정지 중이면 그 정지를 돌려줌, 관리자 호출도 함께)
  GET  /robot/stop               키오스크·대시보드: 해제 전 정지 (없으면 stop=null)
  PUT  /robot/stop/{id}/ack      로봇 server_bridge: /robo_shot/robot/stop 응답 보고
  POST /robot/stop/release       대시보드 [정지 해제] → 브리지가 /robo_shot/robot/reset
로봇은 GET /robot/task 의 stop=true 로 정지 요청을 받는다.
"""

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.application.robot_stop.use_cases import (
    AckStopUseCase,
    GetActiveStopUseCase,
    ReleaseStopUseCase,
    ReportResetUseCase,
    RequestStopUseCase,
    RobotStopDetail,
)
from src.core.dependencies import (
    get_ack_stop_use_case,
    get_active_stop_use_case,
    get_release_stop_use_case,
    get_report_reset_use_case,
    get_request_stop_use_case,
)
from src.domain.robot_stop.exceptions import RobotStopAlreadyReleased, RobotStopNotFoundError
from src.presentation.api.v1.schemas import RobotStopAckRequest, RobotStopItem, RobotStopRequest, RobotStopResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["robot-stop"])


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"success": False, "message": message})


def _ok(stop: RobotStopDetail | None) -> RobotStopResponse:
    return RobotStopResponse(success=True, message="ok", stop=RobotStopItem(**stop.model_dump()) if stop else None)


@router.post("/robot/stop", response_model=RobotStopResponse)
async def request_stop(body: RobotStopRequest, use_case: RequestStopUseCase = Depends(get_request_stop_use_case)):
    try:
        stop = await use_case.execute(body.line_num, body.car_num)
    except Exception as exc:
        logger.exception("POST /robot/stop failed")
        return _error(500, str(exc))
    logger.warning("긴급 정지 요청: %s번 라인 %s (#%s %s)", stop.line_num, stop.car_num, stop.id, stop.status)
    return _ok(stop)


@router.get("/robot/stop", response_model=RobotStopResponse)
async def get_stop(use_case: GetActiveStopUseCase = Depends(get_active_stop_use_case)):
    return _ok(await use_case.execute())


@router.put("/robot/stop/{stop_id}/ack", response_model=RobotStopResponse)
async def ack_stop(stop_id: int, body: RobotStopAckRequest, use_case: AckStopUseCase = Depends(get_ack_stop_use_case)):
    try:
        stop = await use_case.execute(stop_id, body.stopped, body.message)
    except RobotStopNotFoundError as exc:
        return _error(404, str(exc))
    except RobotStopAlreadyReleased as exc:
        return _error(409, str(exc))
    log = logger.warning if body.stopped else logger.error
    log("로봇 정지 응답 #%s: stopped=%s %s", stop_id, body.stopped, body.message or "")
    return _ok(stop)


@router.post("/robot/stop/release", response_model=RobotStopResponse)
async def release_stop(stop_id: int, use_case: ReleaseStopUseCase = Depends(get_release_stop_use_case)):
    try:
        stop = await use_case.execute(stop_id)
    except RobotStopNotFoundError as exc:
        return _error(404, str(exc))
    logger.warning("긴급 정지 해제 #%s (관리자)", stop.id)
    return _ok(stop)


@router.put("/robot/stop/{stop_id}/reset", response_model=RobotStopResponse)
async def report_reset(stop_id: int, success: bool = True, use_case: ReportResetUseCase = Depends(get_report_reset_use_case)):
    try:
        stop = await use_case.execute(stop_id, success)
    except RobotStopNotFoundError as exc:
        return _error(404, str(exc))
    if not success:
        logger.warning("로봇 정지 해제 응답 시간 초과 #%s", stop_id)
    return _ok(stop)
