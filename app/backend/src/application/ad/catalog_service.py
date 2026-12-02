"""MySQL 원본(ad_product) + ChromaDB 벡터 인덱스 단방향 동기화 및 조회 서비스.

원칙:
1. 모든 쓰기(upsert, 활성화/비활성화)는 MySQL(Source of Truth)에 먼저 커밋한 뒤 ChromaDB에 반영한다.
2. 추천 조회 시에는 ChromaDB로 후보 ID를 검색한 뒤, MySQL에서 최신 가격·이미지·판매여부(is_active)를 조합한다.
3. MySQL 일시 장애 시에는 예외를 전파하지 않고 ChromaDB 메타데이터로 폴백해 주유·추천 흐름을 보호한다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime
import json
import logging
from pathlib import Path

from src.application.ad.ports import AdVectorStore
from src.application.unit_of_work import UnitOfWork
from src.domain.ad.value_objects import AdItem, MatchedAd

logger = logging.getLogger(__name__)

DEFAULT_SEED_PATH = Path(__file__).resolve().parents[2] / "infrastructure" / "ad" / "seed_ads.json"


class AdCatalogService:
    """MySQL ad_product 원본 관리 + ChromaDB 벡터 인덱스 동기화 서비스."""

    def __init__(
        self,
        uow_factory: Callable[[], AbstractAsyncContextManager[UnitOfWork]],
        store: AdVectorStore | None = None,
        clock: Callable[[], datetime] = datetime.now,
        seed_path: Path | None = DEFAULT_SEED_PATH,
        store_provider: Callable[[], AdVectorStore | None] | None = None,
    ) -> None:
        self._uow_factory = uow_factory
        self._store = store
        self._store_provider = store_provider
        self._clock = clock
        self._seed_path = seed_path
        self._sync_lock = asyncio.Lock()

    def _resolve_store(self) -> AdVectorStore | None:
        """최초 저장소 초기화가 실패했더라도 이후 호출에서 재연결을 시도한다."""
        if self._store is not None:
            return self._store
        if self._store_provider is None:
            return None
        try:
            resolved = self._store_provider()
        except Exception as exc:  # noqa: BLE001
            logger.warning("ChromaDB 저장소 재연결 실패: %s", exc)
            return None
        if resolved is not None:
            self._store = resolved
        return self._store

    async def seed_if_empty(self) -> int:
        """ad_product 테이블이 비어 있을 때만 최초 1회 seed_ads.json을 적재하고 ChromaDB에 동기화한다."""
        if self._seed_path is None or not self._seed_path.is_file():
            return 0
        async with self._sync_lock:
            async with self._uow_factory() as uow:
                existing = await uow.ad_products.count(active_only=False)
                if existing > 0:
                    return 0
                raw = json.loads(self._seed_path.read_text(encoding="utf-8"))
                raw_items = raw.get("ads", raw.get("items", [])) if isinstance(raw, dict) else raw
                seed_items = [AdItem.model_validate(item) for item in raw_items]
                inserted = await uow.ad_products.upsert_many(seed_items, updated_at=self._clock())
                await uow.commit()

            logger.info("ad_product 초기 시드 %d건 적재 완료 (%s)", inserted, self._seed_path.name)
            await self._sync_to_vector_store_locked()
            return inserted

    async def sync_to_vector_store(self) -> tuple[int, int]:
        """MySQL 활성 상품 전체를 ChromaDB에 동기화하고 비활성/삭제된 잔여 ID를 정리한다."""
        async with self._sync_lock:
            return await self._sync_to_vector_store_locked()

    async def _sync_to_vector_store_locked(self) -> tuple[int, int]:
        store = self._resolve_store()
        if store is None:
            return 0, 0

        async with self._uow_factory() as uow:
            active_items = await uow.ad_products.list_all(active_only=True)

        upserted = 0
        if active_items:
            upserted = await asyncio.to_thread(store.upsert_ads, active_items)

        deleted = 0
        delete_fn = getattr(store, "delete_ads", None)
        if callable(delete_fn):
            active_ids = {item.id for item in active_items}
            existing_in_chroma = await asyncio.to_thread(store.list_ads)
            stale_ids = [item.id for item in existing_in_chroma if item.id not in active_ids]
            if stale_ids:
                deleted = await asyncio.to_thread(delete_fn, stale_ids)

        logger.info("MySQL → ChromaDB 동기화 완료: upserted=%d deleted=%d", upserted, deleted)
        return upserted, deleted

    async def upsert_products(self, items: list[AdItem]) -> tuple[int, int]:
        """중복 ID를 제거(마지막 항목 유지)해 MySQL에 먼저 커밋한 뒤 ChromaDB에 반영한다."""
        deduped = list({item.id: item for item in items}.values())
        async with self._sync_lock:
            async with self._uow_factory() as uow:
                upserted = await uow.ad_products.upsert_many(deduped, updated_at=self._clock())
                total = await uow.ad_products.count(active_only=True)
                await uow.commit()

            store = self._resolve_store()
            if store is not None and deduped:
                try:
                    await asyncio.to_thread(store.upsert_ads, deduped)
                except Exception as exc:  # noqa: BLE001 - 원본(MySQL) 커밋 후 인덱스 동기화 실패는 로그로 남긴다
                    logger.warning("ChromaDB 증분 동기화 실패 (POST /ads/catalog/sync로 재동기화 가능): %s", exc)

            return upserted, total

    async def set_active(self, ad_id: str, is_active: bool) -> bool:
        """상품의 판매·노출 여부(is_active)를 MySQL에 반영하고 ChromaDB를 동기화한다."""
        async with self._sync_lock:
            async with self._uow_factory() as uow:
                updated = await uow.ad_products.set_active(ad_id, is_active, updated_at=self._clock())
                if not updated:
                    return False
                refreshed = (await uow.ad_products.get_active_by_ids([ad_id])).get(ad_id) if is_active else None
                await uow.commit()

            store = self._resolve_store()
            if store is not None:
                try:
                    if is_active and refreshed is not None:
                        await asyncio.to_thread(store.upsert_ads, [refreshed])
                    elif not is_active:
                        delete_fn = getattr(store, "delete_ads", None)
                        if callable(delete_fn):
                            await asyncio.to_thread(delete_fn, [ad_id])
                except Exception as exc:  # noqa: BLE001
                    logger.warning("상품 활성화 변경 후 ChromaDB 동기화 실패 ad_id=%s: %s", ad_id, exc)
            return True

    async def list_products(
        self,
        *,
        active_only: bool = True,
        fallback_store: AdVectorStore | None = None,
    ) -> list[AdItem]:
        """MySQL 원본 상품 목록 조회. DB 장애 시 ChromaDB 메타데이터로 폴백한다."""
        try:
            async with self._uow_factory() as uow:
                return await uow.ad_products.list_all(active_only=active_only)
        except Exception as exc:  # noqa: BLE001
            logger.warning("MySQL 상품 목록 조회 실패 → ChromaDB 폴백: %s", exc)
            target_store = fallback_store or self._resolve_store()
            if target_store is None:
                return []
            return await asyncio.to_thread(target_store.list_ads)

    async def hydrate_matches(self, matches: list[MatchedAd], top_k: int) -> list[MatchedAd]:
        """ChromaDB 후보 매칭 결과를 MySQL 최신 활성 상품 정보로 보강·필터링한다.

        - MySQL에서 비활성화(is_active=False)된 상품은 즉시 제외된다.
        - 가격·이미지·문구가 MySQL에서 변경되었으면 최신 값으로 교체된다.
        - MySQL 일시 장애 시 ChromaDB 메타데이터(matches[:top_k])로 폴백한다.
        """
        if not matches or top_k <= 0:
            return []
        try:
            ids = [m.ad.id for m in matches]
            async with self._uow_factory() as uow:
                fresh_map = await uow.ad_products.get_active_by_ids(ids)
        except Exception as exc:  # noqa: BLE001
            logger.warning("MySQL 최신 상품 조회 실패 → ChromaDB 메타데이터 폴백: %s", exc)
            return matches[:top_k]

        hydrated: list[MatchedAd] = []
        for match in matches:
            fresh = fresh_map.get(match.ad.id)
            if fresh is None:
                continue
            hydrated.append(
                MatchedAd(
                    ad=fresh,
                    similarity=match.similarity,
                    distance=match.distance,
                )
            )
            if len(hydrated) >= top_k:
                break
        return hydrated
