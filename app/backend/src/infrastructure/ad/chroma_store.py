"""ChromaDB 기반 광고 벡터 저장소 (PersistentClient + 코사인 유사도 + 멱등성 upsert)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from src.application.ad.ports import AdStoreError, TextEmbedder
from src.domain.ad.value_objects import AdItem, MatchedAd


class ChromaAdStore:
    """로컬 디스크 영구 저장 ChromaDB 광고 컬렉션 어댑터."""

    def __init__(
        self,
        embedder: TextEmbedder,
        persist_dir: str | Path,
        collection_name: str = "robo_shot_ads",
        client: Any | None = None,
    ) -> None:
        self._embedder = embedder
        self._persist_dir = Path(persist_dir)
        self._collection_name = collection_name
        self._client = client
        self._collection: Any = None

    def _ensure_collection(self) -> Any:
        if self._collection is not None:
            return self._collection

        try:
            if self._client is None:
                import chromadb

                self._persist_dir.mkdir(parents=True, exist_ok=True)
                self._client = chromadb.PersistentClient(path=str(self._persist_dir))

            self._collection = self._client.get_or_create_collection(
                name=self._collection_name,
                metadata={"hnsw:space": "cosine"},
            )
            return self._collection
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"ChromaDB 컬렉션 초기화 실패: {exc}") from exc

    def upsert_ads(self, ads: list[AdItem]) -> int:
        """광고 목록을 중복 없이 멱등성 있게 upsert한다."""
        if not ads:
            return 0
        validated = [ad if isinstance(ad, AdItem) else AdItem.model_validate(ad) for ad in ads]
        collection = self._ensure_collection()

        ids = [ad.id for ad in validated]
        documents = [ad.search_document for ad in validated]
        try:
            embeddings = self._embedder.embed_passages(documents)
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"문서 임베딩 실패: {exc}") from exc
        metadatas = [ad.to_chroma_metadata() for ad in validated]

        try:
            collection.upsert(
                ids=ids,
                embeddings=embeddings,
                documents=documents,
                metadatas=metadatas,
            )
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"ChromaDB upsert 실패: {exc}") from exc
        return len(validated)

    def delete_ads(self, ad_ids: list[str]) -> int:
        """지정한 광고 ID 목록을 ChromaDB에서 제거한다."""
        cleaned = [str(ad_id).strip() for ad_id in ad_ids if str(ad_id).strip()]
        if not cleaned:
            return 0
        collection = self._ensure_collection()
        try:
            collection.delete(ids=cleaned)
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"ChromaDB delete 실패: {exc}") from exc
        return len(cleaned)

    def search(self, query: str, top_k: int = 1) -> list[MatchedAd]:
        """검색 쿼리를 임베딩해 코사인 유사도(1 - distance) 순으로 Top-K 광고를 반환한다."""
        if top_k <= 0 or not (query or "").strip():
            return []

        collection = self._ensure_collection()
        try:
            total = int(collection.count())
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"ChromaDB 건수 조회 실패: {exc}") from exc
        if total == 0:
            return []

        n_results = min(top_k, total)
        try:
            query_embedding = self._embedder.embed_query(query)
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"쿼리 임베딩 실패: {exc}") from exc

        try:
            raw = collection.query(
                query_embeddings=[query_embedding],
                n_results=n_results,
                include=["documents", "metadatas", "distances"],
            )
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"ChromaDB 검색 실패: {exc}") from exc

        ids = (raw.get("ids") or [[]])[0]
        docs = (raw.get("documents") or [[]])[0]
        metas = (raw.get("metadatas") or [[]])[0]
        dists = (raw.get("distances") or [[]])[0]

        matches: list[MatchedAd] = []
        for idx, ad_id in enumerate(ids):
            doc = docs[idx] if idx < len(docs) else ""
            meta = metas[idx] if idx < len(metas) else {}
            distance = float(dists[idx]) if idx < len(dists) else 1.0
            similarity = round(max(-1.0, min(1.0, 1.0 - distance)), 6)
            matches.append(
                MatchedAd(
                    ad=AdItem.from_chroma(ad_id=str(ad_id), document=doc, metadata=meta),
                    similarity=similarity,
                    distance=round(distance, 6),
                )
            )

        matches.sort(key=lambda item: item.similarity, reverse=True)
        return matches

    def list_ads(self) -> list[AdItem]:
        """컬렉션에 저장된 모든 광고 항목을 조회한다."""
        collection = self._ensure_collection()
        try:
            raw = collection.get(include=["documents", "metadatas"])
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"ChromaDB 목록 조회 실패: {exc}") from exc
        ids = raw.get("ids") or []
        docs = raw.get("documents") or []
        metas = raw.get("metadatas") or []

        items: list[AdItem] = []
        for idx, ad_id in enumerate(ids):
            doc = docs[idx] if idx < len(docs) else ""
            meta = metas[idx] if idx < len(metas) else {}
            items.append(AdItem.from_chroma(ad_id=str(ad_id), document=doc, metadata=meta))
        return items

    def count(self) -> int:
        """저장된 광고 건수를 반환한다."""
        collection = self._ensure_collection()
        try:
            return int(collection.count())
        except Exception as exc:  # noqa: BLE001
            raise AdStoreError(f"ChromaDB 건수 조회 실패: {exc}") from exc
