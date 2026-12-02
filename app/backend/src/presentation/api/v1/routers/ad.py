"""상황 인식 맞춤형 광고 추천 API.

- 비동기·비차단 분석 트리거 (`POST /ads/recommendations/trigger`, `/upload`)
- 주유 대기 시점 웹 UI(이미지/동영상 URL) 및 TTS 멘트 텍스트 조회 (`GET /ads/recommendations/{session_id}`, `/by-car/{car_num}`)
- 시연용 시간·날씨 Override 제어 (`GET /ads/context`, `PUT/DELETE /ads/context/override`)
- 외부 광고 카탈로그 적재·조회·코사인 유사도 검색 (`POST /ads/catalog/upsert`, `GET /ads/catalog`, `/search`)
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Path, Query, UploadFile
from fastapi.responses import JSONResponse

from src.application.ad.catalog_service import AdCatalogService
from src.application.ad.context_service import ContextService
from src.application.ad.ports import AdStoreError, AdVectorStore
from src.application.ad.recommendation_service import AdRecommendationService
from src.core.dependencies import (
    get_ad_catalog_service,
    get_ad_context_service,
    get_ad_recommendation_service,
    get_ad_store,
)
from src.presentation.api.v1.schemas import (
    AdCatalogListResponse,
    AdCatalogUpsertRequest,
    AdCatalogUpsertResponse,
    AdContextOverrideRequest,
    AdContextResponse,
    AdRecommendationResponse,
    AdSearchResponse,
    AdTriggerRequest,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ads", tags=["ads"])


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"success": False, "message": message})


def _decode_b64_image(image_b64: str | None) -> bytes | None:
    if not image_b64:
        return None
    raw = image_b64.split(",", 1)[-1].strip()
    return base64.b64decode(raw, validate=True)


@router.post("/recommendations/trigger", response_model=AdRecommendationResponse, status_code=202)
async def trigger_ad_recommendation(
    body: AdTriggerRequest,
    service: AdRecommendationService = Depends(get_ad_recommendation_service),
):
    """스냅샷 이미지(base64)와 현재 컨텍스트로 백그라운드 맞춤 광고 분석을 비차단으로 시작한다."""
    try:
        image_bytes = _decode_b64_image(body.image_b64)
    except (binascii.Error, ValueError):
        return _error(422, "image_b64가 올바른 base64 형식이 아닙니다.")

    rec = service.trigger(
        session_id=body.session_id,
        image_bytes=image_bytes,
        car_num=body.car_num,
        line_num=body.line_num,
        car_bbox=body.car_bbox,
        top_k=body.top_k,
    )
    return AdRecommendationResponse(success=True, message="accepted", recommendation=rec)


@router.post("/recommendations/upload", response_model=AdRecommendationResponse, status_code=202)
async def upload_and_trigger_ad_recommendation(
    session_id: str = Form(..., min_length=1, max_length=100),
    car_num: str | None = Form(default=None, max_length=20),
    line_num: int | None = Form(default=None, ge=1, le=2),
    top_k: int = Form(default=1, ge=1, le=10),
    file: UploadFile | None = File(default=None),
    service: AdRecommendationService = Depends(get_ad_recommendation_service),
):
    """이미지 파일(multipart/form-data)을 업로드해 백그라운드 맞춤 광고 분석을 시작한다."""
    image_bytes = await file.read() if file is not None else None
    rec = service.trigger(
        session_id=session_id,
        image_bytes=image_bytes or None,
        car_num=car_num,
        line_num=line_num,  # type: ignore[arg-type]
        top_k=top_k,
    )
    return AdRecommendationResponse(success=True, message="accepted", recommendation=rec)


@router.get("/recommendations/by-line/{line_num}", response_model=AdRecommendationResponse)
async def get_ad_recommendation_by_line(
    line_num: int = Path(..., ge=1, le=2, description="주유 라인 번호 (1 또는 2)"),
    wait: bool = Query(default=False, description="진행 중인 분석이 있으면 완료까지 잠깐 대기할지 여부"),
    wait_seconds: float = Query(default=5.0, ge=0.1, le=20.0),
    service: AdRecommendationService = Depends(get_ad_recommendation_service),
):
    """주유 라인(1 또는 2) 기준 최신 맞춤 광고 추천 결과 및 TTS 멘트 텍스트를 조회한다."""
    rec = service.get_latest_by_line(line_num)
    if rec is None:
        return _error(404, f"{line_num}번 라인의 광고 추천 세션이 없습니다.")
    if wait and rec.status in ("pending", "running"):
        rec = await service.wait_for_session(rec.session_id, timeout=wait_seconds) or rec
    return AdRecommendationResponse(success=True, message="ok", recommendation=rec)


@router.get("/recommendations/by-car/{car_num}", response_model=AdRecommendationResponse)
async def get_ad_recommendation_by_car(
    car_num: str,
    wait: bool = Query(default=False, description="진행 중인 분석이 있으면 완료까지 잠깐 대기할지 여부"),
    wait_seconds: float = Query(default=5.0, ge=0.1, le=20.0),
    service: AdRecommendationService = Depends(get_ad_recommendation_service),
):
    """차량 번호 기준 최신 맞춤 광고 추천 결과 및 TTS 멘트 텍스트를 조회한다."""
    rec = service.get_latest_by_car(car_num)
    if rec is None:
        return _error(404, f"차량 {car_num}의 광고 추천 세션이 없습니다.")
    if wait and rec.status in ("pending", "running"):
        rec = await service.wait_for_session(rec.session_id, timeout=wait_seconds) or rec
    return AdRecommendationResponse(success=True, message="ok", recommendation=rec)


@router.get("/recommendations/{session_id}", response_model=AdRecommendationResponse)
async def get_ad_recommendation(
    session_id: str,
    wait: bool = Query(default=False, description="진행 중인 분석이 있으면 완료까지 잠깐 대기할지 여부"),
    wait_seconds: float = Query(default=5.0, ge=0.1, le=20.0),
    service: AdRecommendationService = Depends(get_ad_recommendation_service),
):
    """세션 ID 기준 맞춤 광고 추천 결과(제품 이미지/동영상 URL + tts_message 텍스트)를 조회한다."""
    rec = await service.wait_for_session(session_id, timeout=wait_seconds) if wait else service.get_result(session_id)
    if rec is None:
        return _error(404, f"세션 {session_id}의 광고 추천 결과가 없습니다.")
    return AdRecommendationResponse(success=True, message="ok", recommendation=rec)


@router.get("/context", response_model=AdContextResponse)
async def get_ad_context(
    force_refresh: bool = Query(default=False, description="true면 날씨 캐시를 무시하고 즉시 갱신 시도"),
    context_service: ContextService = Depends(get_ad_context_service),
):
    """현재 적용 중인 KST 시간·날씨 메타데이터 및 live/override 모드를 조회한다."""
    ctx = await context_service.get_context(force_refresh=force_refresh)
    return AdContextResponse(success=True, message="ok", context=ctx)


@router.put("/context/override", response_model=AdContextResponse)
async def set_ad_context_override(
    body: AdContextOverrideRequest,
    context_service: ContextService = Depends(get_ad_context_service),
):
    """시연용 Override 모드로 전환해 시간대·날씨·기온·주말 여부를 강제 주입한다."""
    ctx = context_service.set_override(body)
    logger.info(
        "ad context override enabled: time_slot=%s weather=%s temp=%.1f weekend=%s",
        ctx.time_slot,
        ctx.weather_label,
        ctx.temperature_c,
        ctx.is_weekend,
    )
    return AdContextResponse(success=True, message="override enabled", context=ctx)


@router.delete("/context/override", response_model=AdContextResponse)
async def clear_ad_context_override(
    context_service: ContextService = Depends(get_ad_context_service),
):
    """시연용 Override 모드를 해제하고 live 모드로 복귀한다."""
    context_service.clear_override()
    ctx = await context_service.get_context()
    logger.info("ad context override cleared (mode=%s)", ctx.mode)
    return AdContextResponse(success=True, message="override cleared", context=ctx)


@router.post("/catalog/upsert", response_model=AdCatalogUpsertResponse)
async def upsert_ad_catalog(
    body: AdCatalogUpsertRequest,
    store: AdVectorStore = Depends(get_ad_store),
    catalog_service: AdCatalogService = Depends(get_ad_catalog_service),
):
    """광고 상품 목록을 MySQL 원본(ad_product)에 먼저 커밋한 뒤 ChromaDB에 멱등성 있게 동기화한다."""
    try:
        upserted, total = await catalog_service.upsert_products(body.items)
    except Exception as db_exc:  # noqa: BLE001 - DB 미연결 테스트 환경 등에서는 벡터 저장소 직접 적재로 폴백
        logger.warning("MySQL ad_product upsert 실패 → ChromaDB 직접 적재 폴백: %s", db_exc)
        try:
            upserted = await asyncio.to_thread(store.upsert_ads, body.items)
            total = await asyncio.to_thread(store.count)
        except AdStoreError as exc:
            logger.warning("POST /ads/catalog/upsert failed: %s", exc)
            return _error(500, str(exc))
    return AdCatalogUpsertResponse(
        success=True,
        message="upserted",
        upserted_count=upserted,
        total_count=total,
    )


@router.get("/catalog", response_model=AdCatalogListResponse)
async def list_ad_catalog(
    active_only: bool = Query(default=True, description="true면 판매·노출 중인 활성 상품만 조회"),
    store: AdVectorStore = Depends(get_ad_store),
    catalog_service: AdCatalogService = Depends(get_ad_catalog_service),
):
    """MySQL 원본(ad_product) 기준 전체 광고 카탈로그를 조회한다 (DB 장애 시 ChromaDB 폴백)."""
    try:
        items = await catalog_service.list_products(active_only=active_only, fallback_store=store)
        if not items:
            items = await asyncio.to_thread(store.list_ads)
    except AdStoreError as exc:
        logger.warning("GET /ads/catalog failed: %s", exc)
        return _error(500, str(exc))
    return AdCatalogListResponse(
        success=True,
        message="ok",
        total_count=len(items),
        items=items,
    )


@router.post("/catalog/sync")
async def sync_ad_catalog(
    catalog_service: AdCatalogService = Depends(get_ad_catalog_service),
):
    """MySQL ad_product 활성 상품 전체를 ChromaDB 벡터 인덱스로 수동 재동기화한다."""
    try:
        upserted, deleted = await catalog_service.sync_to_vector_store()
    except Exception as exc:  # noqa: BLE001
        logger.warning("POST /ads/catalog/sync failed: %s", exc)
        return _error(500, str(exc))
    return {
        "success": True,
        "message": "synced",
        "upserted_count": upserted,
        "deleted_count": deleted,
    }


@router.patch("/catalog/{ad_id}/active")
async def set_ad_catalog_active(
    ad_id: str,
    is_active: bool = Query(..., description="true: 노출/판매, false: 품절/미노출"),
    catalog_service: AdCatalogService = Depends(get_ad_catalog_service),
):
    """특정 광고 상품의 판매·노출 여부(is_active)를 MySQL에 반영하고 ChromaDB를 즉시 동기화한다."""
    try:
        found = await catalog_service.set_active(ad_id, is_active)
    except Exception as exc:  # noqa: BLE001
        logger.warning("PATCH /ads/catalog/%s/active failed: %s", ad_id, exc)
        return _error(500, str(exc))
    if not found:
        return _error(404, f"광고 상품 {ad_id}을(를) 찾을 수 없습니다.")
    return {
        "success": True,
        "message": "activated" if is_active else "deactivated",
        "id": ad_id,
        "is_active": is_active,
    }


@router.get("/catalog/search", response_model=AdSearchResponse)
async def search_ad_catalog(
    q: str = Query(..., min_length=1, max_length=500, description="검색 쿼리"),
    top_k: int = Query(default=1, ge=1, le=10),
    store: AdVectorStore = Depends(get_ad_store),
):
    """주어진 텍스트 쿼리로 ChromaDB 코사인 유사도 검색을 수행한다."""
    try:
        matches = await asyncio.to_thread(store.search, q, top_k)
    except AdStoreError as exc:
        logger.warning("GET /ads/catalog/search failed: %s", exc)
        return _error(500, str(exc))
    return AdSearchResponse(success=True, message="ok", query=q, matches=matches)
