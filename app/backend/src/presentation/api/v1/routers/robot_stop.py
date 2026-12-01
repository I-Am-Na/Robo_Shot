"""화면 긴급 정지 API.

  POST /robot/stop               키오스크 [긴급 정지] (이미 정지 중이면 그 정지를 돌려줌, 관리자 호출도 함께)
  GET  /robot/stop               키오스크·대시보드: 해제 전 정지 (없으면 stop=null)
  PUT  /robot/stop/{id}/ack      로봇 server_bridge: /robo_shot/robot/stop 응답 보고
  POST /robot/stop/release       대시보드 [정지 해제]
  PUT  /robot/stop/{id}/reset    로봇 server_bridge: 해제 후 /robo_shot/robot/reset 완료 보고
로봇은 GET /robot/task 의 stop=true 로 정지를, reset_id 로 해제 후 reset 할 일을 받는다
(서버에 남으므로 브리지가 재시작돼도 이어서 한다).
"""

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from src.application.robot_stop.use_cases import (
    AckStopUseCase,
    GetActiveStopUseCase,
    MarkResetUseCase,
    ReleaseStopUseCase,
    RequestStopUseCase,
    RobotStopDetail,
)
from src.core.dependencies import (
    get_ack_stop_use_case,
    get_active_stop_use_case,
    get_mark_reset_use_case,
    get_release_stop_use_case,
    get_request_stop_use_case,
)
from src.domain.robot_stop.exceptions import RobotStopAlreadyReleased, RobotStopNotFoundError, RobotStopNotReleased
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
async def release_stop(use_case: ReleaseStopUseCase = Depends(get_release_stop_use_case)):
    try:
        stop = await use_case.execute()
    except RobotStopNotFoundError as exc:
        return _error(404, str(exc))
    logger.warning("긴급 정지 해제 #%s (관리자)", stop.id)
    return _ok(stop)


@router.put("/robot/stop/{stop_id}/reset", response_model=RobotStopResponse)
async def mark_reset(stop_id: int, use_case: MarkResetUseCase = Depends(get_mark_reset_use_case)):
    try:
        stop = await use_case.execute(stop_id)
    except RobotStopNotFoundError as exc:
        return _error(404, str(exc))
    except RobotStopNotReleased as exc:
        return _error(409, str(exc))
    logger.warning("로봇 reset 확인 #%s → 주유 다시 가능", stop_id)
    return _ok(stop)
