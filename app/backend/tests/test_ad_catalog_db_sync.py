"""1안(MySQL 원본 ad_product + ChromaDB 벡터 인덱스 하이브리드) 단위·통합 테스트."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime

import pytest

from src.application.ad.catalog_service import AdCatalogService
from src.application.ad.context_service import ContextService
from src.application.ad.ports import WeatherReading
from src.application.agents.ad_subgraph import build_ad_subgraph
from src.domain.ad.repositories import AdProductRepository
from src.domain.ad.value_objects import AdItem, EnvironmentContext, MatchedAd, SituationAnalysis


class _InMemoryAdProductRepo(AdProductRepository):
    def __init__(self, *, fail_on_read: bool = False) -> None:
        self._items: dict[str, tuple[AdItem, bool]] = {}
        self.fail_on_read = fail_on_read

    async def list_all(self, *, active_only: bool = True) -> list[AdItem]:
        if self.fail_on_read:
            raise RuntimeError("mysql down")
        return [
            item
            for _, (item, active) in sorted(self._items.items())
            if not active_only or active
        ]

    async def get_active_by_ids(self, ad_ids: list[str]) -> dict[str, AdItem]:
        if self.fail_on_read:
            raise RuntimeError("mysql down")
        out: dict[str, AdItem] = {}
        for ad_id in ad_ids:
            entry = self._items.get(ad_id)
            if entry is not None and entry[1]:
                out[ad_id] = entry[0]
        return out

    async def upsert_many(self, items: list[AdItem], *, updated_at: datetime) -> int:
        for item in items:
            self._items[item.id] = (item, True)
        return len(items)

    async def set_active(self, ad_id: str, is_active: bool, *, updated_at: datetime) -> bool:
        entry = self._items.get(ad_id)
        if entry is None:
            return False
        self._items[ad_id] = (entry[0], is_active)
        return True

    async def count(self, *, active_only: bool = False) -> int:
        if active_only:
            return sum(1 for _, active in self._items.values() if active)
        return len(self._items)


class _FakeUoW:
    def __init__(self, repo: _InMemoryAdProductRepo) -> None:
        self.ad_products = repo
        self.committed = 0

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        pass


class _FakeVectorStore:
    def __init__(self, initial: list[AdItem] | None = None) -> None:
        self._ads: dict[str, AdItem] = {a.id: a for a in (initial or [])}
        self.deleted_ids: list[str] = []

    def upsert_ads(self, ads: list[AdItem]) -> int:
        for ad in ads:
            self._ads[ad.id] = ad
        return len(ads)

    def delete_ads(self, ad_ids: list[str]) -> int:
        for ad_id in ad_ids:
            self._ads.pop(ad_id, None)
            self.deleted_ids.append(ad_id)
        return len(ad_ids)

    def list_ads(self) -> list[AdItem]:
        return list(self._ads.values())

    def count(self) -> int:
        return len(self._ads)

    def search(self, query: str, top_k: int = 1) -> list[MatchedAd]:
        items = list(self._ads.values())[:top_k]
        return [
            MatchedAd(ad=item, similarity=round(0.95 - idx * 0.05, 4), distance=round(0.05 + idx * 0.05, 4))
            for idx, item in enumerate(items)
        ]


class _FakeWeatherClient:
    async def fetch(self, latitude: float, longitude: float) -> WeatherReading:
        return WeatherReading(temperature_c=10.0, weather_code=1, weather_label="맑음")


class _FakeLLM:
    async def analyze_situation(self, image_bytes, context: EnvironmentContext, line_num=None) -> SituationAnalysis:
        return SituationAnalysis(
            vehicle_type="세단",
            vehicle_features=["흰색"],
            situation_summary="오전 주유 방문",
            search_query="피로 회복 음료",
        )

    async def generate_tts_message(self, analysis, matched_ad: MatchedAd, context) -> str:
        return f"{matched_ad.ad.product_name} ({matched_ad.ad.price}원) 추천드립니다."


def _ad(ad_id: str, name: str, price: int) -> AdItem:
    return AdItem(
        id=ad_id,
        search_document=f"{name} 설명",
        product_name=name,
        category="음료",
        price=price,
        image_url=f"/static/ads/images/{ad_id}.jpg",
        video_url="",
        ad_copy_hint="테스트",
        fallback_tts_template="폴백",
    )


@pytest.mark.asyncio
async def test_seed_if_empty_is_idempotent_and_syncs_to_chroma():
    now = datetime(2026, 12, 2, 16, 0, 0)
    repo = _InMemoryAdProductRepo()
    store = _FakeVectorStore()

    @asynccontextmanager
    async def uow_factory():
        yield _FakeUoW(repo)

    svc = AdCatalogService(uow_factory=uow_factory, store=store, clock=lambda: now)

    first = await svc.seed_if_empty()
    assert first == 8
    assert await repo.count() == 8
    assert store.count() == 8

    # 두 번째 호출은 기존 DB 데이터를 덮어쓰지 않는다
    second = await svc.seed_if_empty()
    assert second == 0


@pytest.mark.asyncio
async def test_ad_subgraph_hydrates_fresh_price_and_filters_inactive_from_db():
    now = datetime(2026, 12, 2, 16, 0, 0)
    repo = _InMemoryAdProductRepo()
    # ChromaDB에는 옛날 가격(1000원)과 비활성화될 상품(ad_001)이 먼저 들어있는 상황
    stale_1 = _ad("ad_001", "품절 예정 상품", 1000)
    stale_2 = _ad("ad_002", "핫팩", 1500)
    store = _FakeVectorStore([stale_1, stale_2])

    # MySQL 원본에는 ad_001=비활성(품절), ad_002=가격 인상(2300원) 반영
    await repo.upsert_many([stale_1, _ad("ad_002", "핫팩(최신)", 2300)], updated_at=now)
    await repo.set_active("ad_001", False, updated_at=now)

    @asynccontextmanager
    async def uow_factory():
        yield _FakeUoW(repo)

    catalog_svc = AdCatalogService(uow_factory=uow_factory, store=store, clock=lambda: now, seed_path=None)
    ctx_svc = ContextService(weather_client=_FakeWeatherClient(), clock=lambda: now)
    graph = build_ad_subgraph(
        context_service=ctx_svc,
        store=store,
        llm=_FakeLLM(),
        clock=lambda: now,
        catalog_service=catalog_svc,
    )

    out = await graph.ainvoke(
        {
            "session_id": "s1",
            "image_bytes": None,
            "car_num": "12가3456",
            "line_num": 1,
            "car_bbox": None,
            "top_k": 1,
            "created_at": now,
        }
    )
    rec = out["recommendation"]
    assert rec.status == "completed"
    assert rec.matched_ad is not None
    # 품절(ad_001)은 제외되고, 최신 가격(2300원)의 ad_002가 선택되어야 함
    assert rec.matched_ad.ad.id == "ad_002"
    assert rec.matched_ad.ad.price == 2300
    assert rec.matched_ad.ad.product_name == "핫팩(최신)"


@pytest.mark.asyncio
async def test_hydrate_falls_back_to_chroma_when_mysql_fails():
    now = datetime(2026, 12, 2, 16, 0, 0)
    repo = _InMemoryAdProductRepo(fail_on_read=True)
    fallback_item = _ad("ad_001", "박카스 D", 1000)
    store = _FakeVectorStore([fallback_item])

    @asynccontextmanager
    async def uow_factory():
        yield _FakeUoW(repo)

    catalog_svc = AdCatalogService(uow_factory=uow_factory, store=store, clock=lambda: now, seed_path=None)
    matches = store.search("피로", top_k=1)
    hydrated = await catalog_svc.hydrate_matches(matches, top_k=1)

    assert len(hydrated) == 1
    assert hydrated[0].ad.id == "ad_001"
    assert hydrated[0].ad.price == 1000


@pytest.mark.asyncio
async def test_sync_and_set_active_keep_chroma_in_sync():
    now = datetime(2026, 12, 2, 16, 0, 0)
    repo = _InMemoryAdProductRepo()
    store = _FakeVectorStore([_ad("stale_999", "삭제된 상품", 500)])

    @asynccontextmanager
    async def uow_factory():
        yield _FakeUoW(repo)

    svc = AdCatalogService(uow_factory=uow_factory, store=store, clock=lambda: now, seed_path=None)
    upserted, total = await svc.upsert_products([_ad("ad_001", "박카스 D", 1000)])
    assert upserted == 1
    assert total == 1

    # sync_to_vector_store는 MySQL에 없는 stale_999를 ChromaDB에서 정리한다
    synced, deleted = await svc.sync_to_vector_store()
    assert synced == 1
    assert deleted == 1
    assert "stale_999" in store.deleted_ids

    # set_active(False) → ChromaDB에서도 즉시 제거
    ok = await svc.set_active("ad_001", False)
    assert ok is True
    assert store.count() == 0


@pytest.mark.asyncio
async def test_upsert_deduplicates_duplicate_ids_for_both_db_and_vector_store():
    now = datetime(2026, 12, 2, 16, 0, 0)
    repo = _InMemoryAdProductRepo()
    received_batches: list[list[str]] = []

    class _StrictStore(_FakeVectorStore):
        def upsert_ads(self, ads: list[AdItem]) -> int:
            ids = [a.id for a in ads]
            assert len(ids) == len(set(ids)), "ChromaDB rejects duplicate IDs in a single batch"
            received_batches.append(ids)
            return super().upsert_ads(ads)

    store = _StrictStore()

    @asynccontextmanager
    async def uow_factory():
        yield _FakeUoW(repo)

    svc = AdCatalogService(uow_factory=uow_factory, store=store, clock=lambda: now, seed_path=None)
    upserted, total = await svc.upsert_products(
        [_ad("ad_001", "구버전", 1000), _ad("ad_001", "신버전", 1500), _ad("ad_002", "핫팩", 2000)]
    )
    assert upserted == 2
    assert total == 2
    assert received_batches == [["ad_001", "ad_002"]]
    assert (await repo.get_active_by_ids(["ad_001"]))["ad_001"].product_name == "신버전"
    assert store._ads["ad_001"].product_name == "신버전"


@pytest.mark.asyncio
async def test_store_provider_recovers_after_initial_failure():
    now = datetime(2026, 12, 2, 16, 0, 0)
    repo = _InMemoryAdProductRepo()
    await repo.upsert_many([_ad("ad_001", "박카스 D", 1000)], updated_at=now)
    store = _FakeVectorStore()
    attempts = {"n": 0}

    def flaky_provider():
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise RuntimeError("transient chroma init error")
        return store

    @asynccontextmanager
    async def uow_factory():
        yield _FakeUoW(repo)

    svc = AdCatalogService(uow_factory=uow_factory, store_provider=flaky_provider, clock=lambda: now, seed_path=None)

    # 첫 시도 실패 시 예외 없이 (0, 0) 반환
    assert await svc.sync_to_vector_store() == (0, 0)
    # 두 번째 시도에서 저장소가 복구되면 같은 서비스 인스턴스에서 정상 동기화됨
    assert await svc.sync_to_vector_store() == (1, 0)
    assert store.count() == 1
