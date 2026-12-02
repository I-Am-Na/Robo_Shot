"""광고 상품(MySQL 원본) 리포지토리 인터페이스."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from src.domain.ad.value_objects import AdItem


class AdProductRepository(ABC):
    """MySQL ad_product 테이블 접근 포트 (단일 원본 Source of Truth)."""

    @abstractmethod
    async def list_all(self, *, active_only: bool = True) -> list[AdItem]: ...

    @abstractmethod
    async def get_active_by_ids(self, ad_ids: list[str]) -> dict[str, AdItem]: ...

    @abstractmethod
    async def upsert_many(self, items: list[AdItem], *, updated_at: datetime) -> int: ...

    @abstractmethod
    async def set_active(self, ad_id: str, is_active: bool, *, updated_at: datetime) -> bool: ...

    @abstractmethod
    async def count(self, *, active_only: bool = False) -> int: ...
