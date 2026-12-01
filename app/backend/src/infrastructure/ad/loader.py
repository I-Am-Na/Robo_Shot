"""외부 JSON 파일 또는 스키마 리스트를 ChromaDB에 멱등성 있게 적재(upsert)하는 로더 및 CLI.

사용 예시:
  cd app/backend
  .venv/bin/python -m src.infrastructure.ad.loader --file /path/to/ads.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from src.application.ad.ports import AdVectorStore
from src.core.config import settings
from src.domain.ad.value_objects import AdItem
from src.infrastructure.ad.chroma_store import ChromaAdStore
from src.infrastructure.ad.e5_embedder import E5Embedder


def load_ads_from_json(path: str | Path) -> list[AdItem]:
    """외부 JSON 파일([...] 또는 {"ads": [...]} / {"items": [...]})을 AdItem 리스트로 파싱한다."""
    json_path = Path(path)
    raw_data: Any = json.loads(json_path.read_text(encoding="utf-8"))

    if isinstance(raw_data, dict):
        if "ads" in raw_data:
            raw_items = raw_data["ads"]
        elif "items" in raw_data:
            raw_items = raw_data["items"]
        else:
            raise ValueError("JSON 객체는 'ads' 또는 'items' 키를 포함해야 합니다.")
    elif isinstance(raw_data, list):
        raw_items = raw_data
    else:
        raise ValueError("광고 JSON 루트는 배열 또는 객체여야 합니다.")

    if not isinstance(raw_items, list):
        raise ValueError("광고 목록은 JSON 배열이어야 합니다.")

    return [AdItem.model_validate(item) for item in raw_items]


def upsert_ads_from_json(store: AdVectorStore, path: str | Path) -> int:
    """외부 JSON 파일을 읽어 벡터 저장소에 멱등성 있게 upsert한다."""
    ads = load_ads_from_json(path)
    return store.upsert_ads(ads)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="외부 광고 JSON 카탈로그를 ChromaDB에 upsert합니다.")
    parser.add_argument("--file", required=True, help="광고 JSON 파일 경로")
    parser.add_argument("--chroma-dir", default=settings.ad_chroma_dir, help="ChromaDB 영구 저장 디렉터리")
    parser.add_argument("--collection", default=settings.ad_chroma_collection, help="ChromaDB 컬렉션 이름")
    parser.add_argument("--embedding-model", default=settings.ad_embedding_model, help="임베딩 모델 이름")
    args = parser.parse_args(argv)

    embedder = E5Embedder.get_instance(args.embedding_model)
    embedder.preload()
    store = ChromaAdStore(
        embedder=embedder,
        persist_dir=args.chroma_dir,
        collection_name=args.collection,
    )
    upserted = upsert_ads_from_json(store, args.file)
    print(f"Upserted {upserted} ads into '{args.collection}' (total={store.count()}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
