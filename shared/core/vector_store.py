"""추상 인터페이스 기반 팩토리.

호출부는 구체 벤더 클래스(ChatOpenAI, PGVector, psycopg.Connection ...)를 알지 못하고
BaseChatModel / Embeddings / VectorStore / DBConnection(Protocol) 만 다룬다.
제공자·백엔드 교체는 환경변수(LLM_PROVIDER, EMBEDDING_PROVIDER, VECTOR_STORE_BACKEND)로 한다.
"""
from __future__ import annotations

import threading
from functools import lru_cache
from typing import Any, Protocol, runtime_checkable

from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.vectorstores import VectorStore

from shared.core.config import get_settings
from shared.core.logger import get_logger
from shared.exceptions import ConfigurationException, DatabaseException

logger = get_logger(__name__)


@runtime_checkable
class DBConnection(Protocol):
    """DB-API 2.0 스타일 연결 객체가 만족해야 하는 최소 계약."""

    def cursor(self, *args: Any, **kwargs: Any) -> Any: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


def get_llm(**overrides: Any) -> BaseChatModel:
    """설정된 제공자의 채팅 모델을 BaseChatModel 로 반환한다."""
    s = get_settings()
    model = overrides.pop("model", s.llm_model)
    effort = overrides.pop("reasoning_effort", s.llm_reasoning_effort)

    if s.llm_provider == "openai":
        from langchain_openai import ChatOpenAI

        if s.openai_api_key is None:
            raise ConfigurationException("OPENAI_API_KEY 가 설정되지 않았습니다.")
        return ChatOpenAI(
            model=model,
            reasoning_effort=effort,
            api_key=s.openai_api_key,
            timeout=s.llm_timeout_sec,
            max_retries=2,
            **overrides,
        )

    if s.llm_provider == "anthropic":
        try:
            from langchain_anthropic import ChatAnthropic  # 선택 의존성
        except ImportError as e:
            raise ConfigurationException(
                "LLM_PROVIDER=anthropic 은 `uv add langchain-anthropic` 이 필요합니다."
            ) from e
        if s.anthropic_api_key is None:
            raise ConfigurationException("ANTHROPIC_API_KEY 가 설정되지 않았습니다.")
        return ChatAnthropic(model=model, api_key=s.anthropic_api_key, **overrides)

    raise ConfigurationException(f"지원하지 않는 LLM_PROVIDER: {s.llm_provider}")


@lru_cache
def get_embeddings() -> Embeddings:
    s = get_settings()
    if s.embedding_provider == "openai":
        from langchain_openai import OpenAIEmbeddings

        if s.openai_api_key is None:
            raise ConfigurationException("OPENAI_API_KEY 가 설정되지 않았습니다.")
        return OpenAIEmbeddings(model=s.embedding_model, api_key=s.openai_api_key)
    raise ConfigurationException(f"지원하지 않는 EMBEDDING_PROVIDER: {s.embedding_provider}")


_vector_stores: dict[str, VectorStore] = {}
_store_lock = threading.Lock()


def get_vector_store(collection_name: str) -> VectorStore:
    """컬렉션별 VectorStore 를 반환한다 (프로세스 내 캐시).

    pgvector: 코사인 거리 + JSONB 메타데이터(use_jsonb=True) — `$eq`, `$lte` 등 필터 지원.
    """
    if collection_name in _vector_stores:
        return _vector_stores[collection_name]
    with _store_lock:  # 동시 첫 호출 시 SQLAlchemy 테이블 중복 정의 방지
        if collection_name not in _vector_stores:
            _vector_stores[collection_name] = _create_vector_store(collection_name)
    return _vector_stores[collection_name]


def _create_vector_store(collection_name: str) -> VectorStore:
    s = get_settings()
    if s.vector_store_backend == "pgvector":
        from langchain_postgres import PGVector
        from langchain_postgres.vectorstores import DistanceStrategy

        try:
            store: VectorStore = PGVector(
                embeddings=get_embeddings(),
                collection_name=collection_name,
                connection=s.sqlalchemy_url,
                distance_strategy=DistanceStrategy.COSINE,
                use_jsonb=True,
                create_extension=True,
            )
        except Exception as e:
            raise DatabaseException(f"PGVector 연결 실패 ({s.masked_db_url()}): {e}") from e
    elif s.vector_store_backend == "inmemory":
        from langchain_core.vectorstores import InMemoryVectorStore

        store = InMemoryVectorStore(embedding=get_embeddings())
    else:
        raise ConfigurationException(f"지원하지 않는 VECTOR_STORE_BACKEND: {s.vector_store_backend}")

    logger.info("VectorStore 준비: backend=%s collection=%s", s.vector_store_backend, collection_name)
    return store


def get_raw_db_connection() -> DBConnection:
    """원시 SQL(해시 조회, ID 조회 등)용 DB 연결. 호출부가 close() 책임을 진다."""
    import psycopg

    s = get_settings()
    try:
        return psycopg.connect(s.psycopg_url, connect_timeout=5)
    except Exception as e:
        raise DatabaseException(f"DB 연결 실패 ({s.masked_db_url()}): {e}") from e


def fetch_collection_rows(
    collection_name: str, fields: tuple[str, ...] = ("id",)
) -> list[dict[str, Any]]:
    """컬렉션에 저장된 행을 백엔드와 무관하게 조회한다.

    fields: "id", "document", "cmetadata" 중 선택.
    """
    s = get_settings()
    if s.vector_store_backend == "inmemory":
        store = get_vector_store(collection_name)
        rows = []
        for doc_id, rec in getattr(store, "store", {}).items():
            row = {"id": doc_id, "document": rec.get("text"), "cmetadata": rec.get("metadata", {})}
            rows.append({k: row[k] for k in fields})
        return rows

    allowed = {"id": "e.id", "document": "e.document", "cmetadata": "e.cmetadata"}
    cols = ", ".join(allowed[f] for f in fields)
    sql = (
        f"SELECT {cols} FROM langchain_pg_embedding e "
        "JOIN langchain_pg_collection c ON e.collection_id = c.uuid "
        "WHERE c.name = %s"
    )
    conn = get_raw_db_connection()
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(sql, (collection_name,))
            except Exception as e:  # 테이블이 아직 없으면 빈 컬렉션
                if "does not exist" in str(e):
                    conn.rollback()
                    return []
                raise
            return [dict(zip(fields, r)) for r in cur.fetchall()]
    finally:
        conn.close()
