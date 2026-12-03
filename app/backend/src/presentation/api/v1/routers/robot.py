import logging

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from src.application.car.use_cases import GetRobotTaskUseCase
from src.application.robot_link.heartbeat import RobotHeartbeat
from src.application.robot_action.dto import CreateRobotActionInput, UpdateRobotActionInput
from src.application.robot_action.use_cases import (
    CreateRobotActionUseCase,
    GetTodayStatsUseCase,
    ListRobotActionsUseCase,
    UpdateRobotActionUseCase,
)
from src.application.robot_action_log.dto import CreateRobotActionLogInput
from src.application.robot_action_log.use_cases import CreateRobotActionLogUseCase, ListRobotActionLogsUseCase
from src.core.dependencies import (
    get_create_robot_action_log_use_case,
    get_create_robot_action_use_case,
    get_list_robot_action_logs_use_case,
    get_list_robot_actions_use_case,
    get_robot_heartbeat,
    get_today_stats_use_case,
    get_robot_task_use_case,
    get_update_robot_action_use_case,
)
from src.domain.car.exceptions import CarNotFoundError
from src.domain.robot_action.exceptions import InvalidRobotActionTransition, RobotActionNotFoundError
from src.presentation.api.v1.schemas import (
    RobotActionCreateRequest,
    RobotActionItem,
    RobotActionListResponse,
    RobotActionLogCreateRequest,
    RobotActionLogItem,
    RobotActionLogListResponse,
    RobotActionLogResponse,
    RobotActionResponse,
    RobotActionUpdateRequest,
    RobotLinkResponse,
    RobotTaskResponse,
    TodayStatsResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["robot"])


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"success": False, "message": message})


@router.get("/robot/task", response_model=RobotTaskResponse)
async def get_robot_task(
    use_case: GetRobotTaskUseCase = Depends(get_robot_task_use_case),
    heartbeat: RobotHeartbeat = Depends(get_robot_heartbeat),
):
    """주유 로봇 polling용.

    결제가 끝난(paid) 차량이 있으면 start=true와 차량 정보를 준다.
    로봇은 주유를 마치면 PUT /car/{car_num}/complete 를 호출한다.
    완료 전까지는 같은 차량이 계속 내려오므로, 로봇은 이미 주유 중인 car_num이면 무시한다.
    긴급 정지 중이면 stop=true, stop_id 를 주고 start=false (주유 중이어도 매번 확인해야 한다).
    이 호출이 곧 '로봇 연결됨' 신호다 (GET /robot/link). DB가 실패해도 로봇은 살아 있으므로 먼저 기록한다.
    """
    heartbeat.beat()
    try:
        task = await use_case.execute()
    except Exception as exc:
        logger.exception("GET /robot/task failed")
        return JSONResponse(status_code=500, content={"success": False, "message": str(exc), "start": False})
    return RobotTaskResponse(
        success=True,
        message="stop" if task.stop else ("start" if task.start else "no task"),
        start=task.start,
        car_num=task.car_num,
        line_num=task.line_num,
        fuel_type=task.fuel_type.value if task.fuel_type else None,
        amount=task.amount,
        unit_price=task.unit_price,
        stop=task.stop,
        stop_id=task.stop_id,
        reset_id=task.reset_id,
    )


@router.get("/robot/link", response_model=RobotLinkResponse)
async def get_robot_link(heartbeat: RobotHeartbeat = Depends(get_robot_heartbeat)):
    """대시보드용: 로봇 PC(server_bridge)가 마지막으로 GET /robot/task 를 부른 지 얼마나 됐는지."""
    s = heartbeat.status()
    return RobotLinkResponse(
        success=True,
        message="connected" if s.connected else ("never" if s.last_seen_at is None else "lost"),
        connected=s.connected,
        last_seen_at=s.last_seen_at,
        seconds_since=s.seconds_since,
        timeout_seconds=s.timeout_s,
    )


@router.get("/robot/stats/today", response_model=TodayStatsResponse)
async def get_today_stats(use_case: GetTodayStatsUseCase = Depends(get_today_stats_use_case)):
    """대시보드 '오늘 현황': 오늘 끝난 주유 건수·금액·주유량·실패율."""
    s = await use_case.execute()
    return TodayStatsResponse(
        success=True, count=s.count, succeeded=s.succeeded, failed=s.failed,
        amount=s.amount, liters=s.liters, fail_rate=s.fail_rate,
    )


# --- 로봇 실행 기록 (robot_action) : 중간 연결 노드가 호출 ---

@router.post("/robot/actions", response_model=RobotActionResponse, status_code=201)
async def create_robot_action(
    body: RobotActionCreateRequest,
    use_case: CreateRobotActionUseCase = Depends(get_create_robot_action_use_case),
):
    """로봇에 주유 goal을 보낼 때 기록 생성 (status=requested). 응답의 action.id로 이후 갱신한다."""
    try:
        action = await use_case.execute(
            CreateRobotActionInput(
                car_num=body.car_num, line_num=body.line_num, fuel_type=body.fuel_type.value, amount=body.amount
            )
        )
    except CarNotFoundError as exc:
        return _error(404, str(exc))
    except Exception as exc:
        logger.exception("POST /robot/actions failed")
        return _error(500, str(exc))
    return RobotActionResponse(success=True, message="created", action=RobotActionItem(**action.model_dump()))


@router.put("/robot/actions/{action_id}", response_model=RobotActionResponse)
async def update_robot_action(
    action_id: int,
    body: RobotActionUpdateRequest,
    use_case: UpdateRobotActionUseCase = Depends(get_update_robot_action_use_case),
):
    """수락(running)·단계 진행(running + step)·결과(succeeded/failed/canceled/rejected) 기록."""
    try:
        action = await use_case.execute(action_id, UpdateRobotActionInput(**body.model_dump()))
    except RobotActionNotFoundError as exc:
        return _error(404, str(exc))
    except InvalidRobotActionTransition as exc:
        return _error(409, str(exc))
    except Exception as exc:
        logger.exception("PUT /robot/actions/%s failed", action_id)
        return _error(500, str(exc))
    return RobotActionResponse(success=True, message="updated", action=RobotActionItem(**action.model_dump()))


@router.get("/robot/actions", response_model=RobotActionListResponse)
async def list_robot_actions(
    limit: int = Query(50, ge=1, le=200),
    car_num: str | None = Query(None, description="특정 차량만"),
    use_case: ListRobotActionsUseCase = Depends(get_list_robot_actions_use_case),
):
    """로봇 실행 기록. 최근 것부터."""
    try:
        actions = await use_case.execute(limit, car_num)
    except Exception as exc:
        logger.exception("GET /robot/actions failed")
        return _error(500, str(exc))
    return RobotActionListResponse(
        success=True, message="ok", actions=[RobotActionItem(**a.model_dump()) for a in actions]
    )


# --- 로봇 실행 단계별 이력 (robot_action_log) : 로봇이 각 단계를 끝낼 때마다 호출 ---

@router.post("/robot/actions/{action_id}/logs", response_model=RobotActionLogResponse)
async def create_robot_action_log(
    action_id: int,
    body: RobotActionLogCreateRequest,
    use_case: CreateRobotActionLogUseCase = Depends(get_create_robot_action_log_use_case),
):
    """로봇이 9단계 중 하나를 끝낼 때 호출. DISPENSE·HOME 등 로그 대상이 아니면 log=null로 조용히 무시."""
    try:
        log = await use_case.execute(action_id, CreateRobotActionLogInput(**body.model_dump()))
    except RobotActionNotFoundError as exc:
        return _error(404, str(exc))
    except Exception as exc:
        logger.exception("POST /robot/actions/%s/logs failed", action_id)
        return _error(500, str(exc))
    return RobotActionLogResponse(
        success=True,
        message="created" if log else "skipped: not a logged step",
        log=RobotActionLogItem(**log.model_dump()) if log else None,
    )


@router.get("/robot/actions/{action_id}/logs", response_model=RobotActionLogListResponse)
async def list_robot_action_logs(
    action_id: int,
    use_case: ListRobotActionLogsUseCase = Depends(get_list_robot_action_logs_use_case),
):
    """주유 1건의 단계별 로그(최대 9개, 순서대로) + 건 요약."""
    try:
        action, logs = await use_case.execute(action_id)
    except RobotActionNotFoundError as exc:
        return _error(404, str(exc))
    except Exception as exc:
        logger.exception("GET /robot/actions/%s/logs failed", action_id)
        return _error(500, str(exc))
    return RobotActionLogListResponse(
        success=True, message="ok",
        action=RobotActionItem(**action.model_dump()),
        logs=[RobotActionLogItem(**l.model_dump()) for l in logs],
    )
