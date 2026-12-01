"""SHA-256 해시 대조 기반 증분 인덱싱."""
from __future__ import annotations

from collections import defaultdict

from shared.core.config import get_settings
from shared.core.logger import get_logger
from shared.core.vector_store import fetch_collection_rows, get_vector_store
from shared.exceptions import ExternalServiceException
from src.chatbot.chunker import chunk_id, load_policy_documents, make_splitter, split_document, strategy_params
from src.chatbot.schemas import ChunkStrategy, DocumentIndexResult, IndexResponse

logger = get_logger(__name__)


def _fetch_existing_hashes(doc_ids: list[str]) -> dict[str, dict[str, str]]:
    """{doc_id: {chunk_id: content_hash}} — 이미 적재된 청크의 해시 목록."""
    s = get_settings()
    wanted = set(doc_ids)
    existing: dict[str, dict[str, str]] = defaultdict(dict)
    for row in fetch_collection_rows(s.policy_collection, ("id", "cmetadata")):
        meta = row["cmetadata"] or {}
        if meta.get("doc_id") in wanted:
            existing[meta["doc_id"]][row["id"]] = meta.get("content_hash", "")
    return existing


def index_documents(strategy: ChunkStrategy = "small", doc_ids: list[str] | None = None) -> IndexResponse:
    s = get_settings()
    docs = load_policy_documents(doc_ids)
    size, overlap = strategy_params(strategy)
    splitter = make_splitter(size, overlap)
    store = get_vector_store(s.policy_collection)
    existing = _fetch_existing_hashes([d.doc_id for d in docs])

    results: list[DocumentIndexResult] = []
    for doc in docs:
        chunks = split_document(doc, splitter, strategy)
        ids = [chunk_id(doc.doc_id, c.metadata["chunk_index"], c.metadata["content_hash"]) for c in chunks]
        stored = existing.get(doc.doc_id, {})

        new_docs, new_ids = [], []
        for cid, c in zip(ids, chunks):
            # ID 와 해시가 모두 같으면 미변경 청크 -> 임베딩 API 호출 생략
            if stored.get(cid) == c.metadata["content_hash"]:
                continue
            new_docs.append(c)
            new_ids.append(cid)

        # 문서가 바뀌어 더 이상 존재하지 않는 청크는 삭제 (Top-K 오염 방지)
        stale = [cid for cid in stored if cid not in set(ids)]
        try:
            if stale:
                store.delete(ids=stale)
            if new_docs:
                store.add_documents(new_docs, ids=new_ids)
        except Exception as e:
            raise ExternalServiceException(f"{doc.doc_id} 적재 실패: {e}") from e

        r = DocumentIndexResult(
            doc_id=doc.doc_id, total_chunks=len(chunks), indexed_chunks=len(new_docs),
            skipped_chunks=len(chunks) - len(new_docs), deleted_chunks=len(stale),
        )
        logger.info("[index] %s strategy=%s total=%d indexed=%d skipped=%d deleted=%d",
                    doc.doc_id, strategy, r.total_chunks, r.indexed_chunks, r.skipped_chunks, r.deleted_chunks)
        results.append(r)

    resp = IndexResponse(
        chunk_strategy=strategy,
        total_documents=len(results),
        total_chunks=sum(r.total_chunks for r in results),
        indexed_chunks=sum(r.indexed_chunks for r in results),
        skipped_chunks=sum(r.skipped_chunks for r in results),
        deleted_chunks=sum(r.deleted_chunks for r in results),
        embedding_calls_saved=sum(r.skipped_chunks for r in results),
        documents=results,
    )
    logger.info("[index] 완료: docs=%d total=%d indexed=%d skipped=%d deleted=%d",
                resp.total_documents, resp.total_chunks, resp.indexed_chunks, resp.skipped_chunks,
                resp.deleted_chunks)
    return resp
