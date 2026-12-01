"""관리자 호출 API.

  POST /alerts               키오스크 [도움 요청]·[관리자 호출] (같은 라인에 진행 중이면 그 알림을 갱신)
  GET  /alerts               대시보드: active=true 면 처리 안 된 것만, line_num 으로 라인별 (키오스크)
  PUT  /alerts/{id}/ack      대시보드 [확인]
  PUT  /alerts/{id}/resolve  대시보드 [해결]
로봇 주유 실패(fault)는 PUT /robot/actions/{id} 가 failed 를 받을 때 서버가 자동으로 만든다.
"""

import logging

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from src.application.alert.dto import AlertDetail, RaiseAlertInput
from src.application.alert.use_cases import (
    AcknowledgeAlertUseCase,
    ListAlertsUseCase,
    RaiseAlertUseCase,
    ResolveAlertUseCase,
)
from src.core.dependencies import (
    get_acknowledge_alert_use_case,
    get_list_alerts_use_case,
    get_raise_alert_use_case,
    get_resolve_alert_use_case,
)
from src.domain.alert.exceptions import AlertNotFoundError, InvalidAlertTransition
from src.presentation.api.v1.schemas import AlertCreateRequest, AlertItem, AlertListResponse, AlertResponse

logger = logging.getLogger(__name__)

router = APIRouter(tags=["alert"])


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"success": False, "message": message})


def _item(a: AlertDetail) -> AlertItem:
    return AlertItem(**a.model_dump())


@router.post("/alerts", response_model=AlertResponse)
async def raise_alert(body: AlertCreateRequest, use_case: RaiseAlertUseCase = Depends(get_raise_alert_use_case)):
    try:
        alert = await use_case.execute(RaiseAlertInput(**body.model_dump()))
    except Exception as exc:
        logger.exception("POST /alerts failed")
        return _error(500, str(exc))
    logger.warning("관리자 호출: %s %s번 라인 %s (#%s %s)", alert.kind, alert.line_num, alert.car_num, alert.id, alert.status)
    return AlertResponse(success=True, message="ok", alert=_item(alert))


@router.get("/alerts", response_model=AlertListResponse)
async def list_alerts(
    active: bool = Query(False, description="true면 처리 안 된(open·acknowledged) 것만"),
    line_num: int | None = Query(None, ge=1, le=2),
    limit: int = Query(20, ge=1, le=100),
    use_case: ListAlertsUseCase = Depends(get_list_alerts_use_case),
):
    alerts = await use_case.execute(active, line_num, limit)
    return AlertListResponse(success=True, message="ok", alerts=[_item(a) for a in alerts])


async def _change(alert_id: int, use_case) -> AlertResponse | JSONResponse:
    try:
        alert = await use_case.execute(alert_id)
    except AlertNotFoundError as exc:
        return _error(404, str(exc))
    except InvalidAlertTransition as exc:
        return _error(409, str(exc))
    return AlertResponse(success=True, message="ok", alert=_item(alert))


@router.put("/alerts/{alert_id}/ack", response_model=AlertResponse)
async def acknowledge_alert(alert_id: int, use_case: AcknowledgeAlertUseCase = Depends(get_acknowledge_alert_use_case)):
    return await _change(alert_id, use_case)


@router.put("/alerts/{alert_id}/resolve", response_model=AlertResponse)
async def resolve_alert(alert_id: int, use_case: ResolveAlertUseCase = Depends(get_resolve_alert_use_case)):
    return await _change(alert_id, use_case)
