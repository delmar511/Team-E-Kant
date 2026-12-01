"""부서 Pre-filtering + 유사도 임계치 Retriever."""
from __future__ import annotations

from langchain_core.documents import Document
from langchain_core.vectorstores import VectorStoreRetriever

from shared.core.config import get_settings
from shared.core.logger import get_logger
from shared.core.vector_store import get_vector_store
from shared.exceptions import ExternalServiceException

logger = get_logger(__name__)


def department_filter(department: str | None) -> dict | None:
    """PGVector JSONB 필터. 부서 지정 시 검색 대상 자체를 해당 부서 청크로 좁힌다."""
    return {"department": {"$eq": department}} if department else None


def build_retriever(department: str | None, k: int, score_threshold: float) -> VectorStoreRetriever:
    """LangChain 표준 Retriever 구성 (다른 체인에 꽂아 쓸 때용)."""
    search_kwargs: dict = {"k": k, "score_threshold": score_threshold}
    if department:
        search_kwargs["filter"] = department_filter(department)
    return get_vector_store(get_settings().policy_collection).as_retriever(
        search_type="similarity_score_threshold", search_kwargs=search_kwargs
    )


def retrieve_with_scores(
    question: str, department: str | None, k: int, score_threshold: float
) -> list[tuple[Document, float]]:
    """build_retriever 와 같은 조건으로 검색하되, 출처 표기를 위해 점수를 함께 돌려준다."""
    store = get_vector_store(get_settings().policy_collection)
    try:
        hits = store.similarity_search_with_relevance_scores(
            question, k=k, filter=department_filter(department), score_threshold=score_threshold
        )
    except Exception as e:
        raise ExternalServiceException(f"벡터 검색 실패: {e}") from e
    logger.info("[retrieve] dept=%s k=%d threshold=%.2f -> %d hit(s) %s", department, k, score_threshold,
                len(hits), [(d.metadata.get("doc_id"), d.metadata.get("chunk_index"), round(s, 3)) for d, s in hits])
    return hits
