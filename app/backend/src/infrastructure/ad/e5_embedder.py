"""intfloat/multilingual-e5-small 싱글톤 임베딩 래퍼.

E5 모델 규격에 맞춰 적재 문서는 'passage: ', 검색 쿼리는 'query: ' 접두어를 강제하고
코사인 유사도 계산을 위해 항상 normalize_embeddings=True 로 정규화 벡터를 생성한다.
"""

from __future__ import annotations

from collections.abc import Callable
import threading
from typing import Any

DEFAULT_EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
PASSAGE_PREFIX = "passage: "
QUERY_PREFIX = "query: "


def format_passage(text: str) -> str:
    """문서 적재용 'passage: ' 접두어를 중복 없이 강제 적용한다."""
    stripped = (text or "").strip()
    if stripped.startswith(PASSAGE_PREFIX):
        return stripped
    return f"{PASSAGE_PREFIX}{stripped}"


def format_query(text: str) -> str:
    """검색 쿼리용 'query: ' 접두어를 중복 없이 강제 적용한다."""
    stripped = (text or "").strip()
    if stripped.startswith(QUERY_PREFIX):
        return stripped
    return f"{QUERY_PREFIX}{stripped}"


def _default_model_factory(model_name: str) -> Any:
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name)


def _to_float_matrix(vectors: Any) -> list[list[float]]:
    if hasattr(vectors, "tolist"):
        vectors = vectors.tolist()
    return [[float(x) for x in row] for row in vectors]


class E5Embedder:
    """E5 로컬 임베딩 모델 싱글톤 래퍼."""

    _instances: dict[str, E5Embedder] = {}
    _registry_lock = threading.Lock()

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        model_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self._model_name = model_name
        self._model_factory = model_factory or _default_model_factory
        self._model: Any = None
        self._load_lock = threading.Lock()

    @classmethod
    def get_instance(cls, model_name: str = DEFAULT_EMBEDDING_MODEL) -> E5Embedder:
        """모델명 기준 싱글톤 인스턴스를 반환한다."""
        with cls._registry_lock:
            instance = cls._instances.get(model_name)
            if instance is None:
                instance = cls(model_name=model_name)
                cls._instances[model_name] = instance
            return instance

    @classmethod
    def reset_instances(cls) -> None:
        """테스트 격리를 위해 싱글톤 캐시를 초기화한다."""
        with cls._registry_lock:
            cls._instances.clear()

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def preload(self) -> None:
        """서버 시작 시 1회만 모델을 메모리에 선로딩한다."""
        if self._model is not None:
            return
        with self._load_lock:
            if self._model is None:
                self._model = self._model_factory(self._model_name)

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        """문서(passage) 리스트를 정규화 임베딩 벡터 리스트로 변환한다."""
        if not texts:
            return []
        self.preload()
        prefixed = [format_passage(text) for text in texts]
        vectors = self._model.encode(prefixed, normalize_embeddings=True)
        return _to_float_matrix(vectors)

    def embed_query(self, text: str) -> list[float]:
        """검색 쿼리를 'query: ' 접두어와 함께 단일 정규화 임베딩 벡터로 변환한다."""
        self.preload()
        prefixed = format_query(text)
        vectors = self._model.encode([prefixed], normalize_embeddings=True)
        matrix = _to_float_matrix(vectors)
        return matrix[0]
