from __future__ import annotations

from statistics import mean

from shared.core.logger import get_logger
from src.chatbot.chunker import SEPARATORS, load_policy_documents, make_splitter, split_document
from src.chatbot.generator import generate_cited_answer
from src.chatbot.retriever import retrieve_with_scores
from src.chatbot.schemas import (
    AskRequest, AskResponse, ChunkPreviewRequest, ChunkPreviewResponse, ChunkSample,
    ChunkStrategyResult, SourceItem,
)

logger = get_logger(__name__)


def preview_chunks(req: ChunkPreviewRequest) -> ChunkPreviewResponse:
    docs = load_policy_documents([req.doc_id] if req.doc_id else None)

    def run(size: int, label: str) -> ChunkStrategyResult:
        overlap = int(size * req.chunk_overlap_ratio)
        splitter = make_splitter(size, overlap)
        chunks = [c for d in docs for c in split_document(d, splitter, label)]  # type: ignore[arg-type]
        lengths = [len(c.page_content) for c in chunks]
        return ChunkStrategyResult(
            chunk_size=size, chunk_overlap=overlap, total_chunks=len(chunks),
            avg_chunk_length=round(mean(lengths), 1) if lengths else 0, max_chunk_length=max(lengths, default=0),
            samples=[ChunkSample(chunk_index=c.metadata["chunk_index"], section=c.metadata["section"],
                                 length=len(c.page_content), content=c.page_content)
                     for c in chunks[: req.sample_count]],
        )

    small, large = run(req.small_chunk_size, "small"), run(req.large_chunk_size, "large")
    logger.info("[preview] docs=%d small(%d)=%d chunks, large(%d)=%d chunks", len(docs),
                req.small_chunk_size, small.total_chunks, req.large_chunk_size, large.total_chunks)
    return ChunkPreviewResponse(documents=[d.doc_id for d in docs], separators=SEPARATORS, small=small, large=large)


def ask(req: AskRequest) -> AskResponse:
    hits = retrieve_with_scores(req.question, req.department, req.top_k, req.score_threshold)
    docs = [d for d, _ in hits]
    answer, cited = generate_cited_answer(req.question, docs)

    # 검색된 전체가 아니라 LLM 이 실제 인용한 번호의 메타데이터만 출처로 반환
    sources = []
    for n in cited:
        doc, score = hits[n - 1]
        m = doc.metadata
        sources.append(SourceItem(
            citation_number=n, doc_id=m["doc_id"], title=m["title"], department=m["department"],
            section=m["section"], chunk_index=m["chunk_index"], relevance_score=round(score, 4),
            snippet=doc.page_content.split("\n", 1)[-1][:160],
        ))
    return AskResponse(question=req.question, department=req.department, answer=answer, sources=sources,
                       retrieved_count=len(hits), cited_numbers=cited)
