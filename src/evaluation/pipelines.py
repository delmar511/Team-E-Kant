"""평가 대상 RAG 파이프라인 2종 (사내 규정 코퍼스).

- vector_only   (Baseline): PGVector 코사인 Top-K -> 답변 생성
- hybrid_rerank (Improved): BM25 + Vector 가중치 RRF -> LLM 2단계 Re-ranking -> Top-K -> 답변 생성
두 모드 모두 생성기(generate_cited_answer)와 Top-K 는 같다. 검색 단계만 다르다.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field
from rank_bm25 import BM25Okapi

from shared.core.config import get_settings
from shared.core.logger import get_logger
from shared.core.vector_store import fetch_collection_rows, get_llm, get_vector_store
from shared.exceptions import ExternalServiceException, InvalidRequestException
from src.chatbot.generator import generate_cited_answer
from src.evaluation.schemas import GoldenQAItem, PipelineMode
from src.recommend.hybrid import weighted_rrf
from src.recommend.tokenizer import has_model_code, tokenize

logger = get_logger(__name__)
_CITE = re.compile(r"\s*\[\d+\]")
FIRST_STAGE_K = 10


@dataclass
class CollectedSample:
    item: GoldenQAItem
    contexts: list[str]
    chunk_ids: list[str]
    doc_ids: list[str]
    answer: str


# ---------------- 정책 청크 BM25 (PGVector 컬렉션 내용으로 구성) ----------------
_bm25_cache: dict = {}


def _policy_bm25() -> tuple[BM25Okapi, list[Document], list[str]]:
    rows = fetch_collection_rows(get_settings().policy_collection, ("id", "document", "cmetadata"))
    if not rows:
        raise InvalidRequestException("규정 컬렉션이 비어 있습니다. 먼저 POST /v1/chatbot/documents/index 를 호출하세요.",
                                      code="POLICY_NOT_INDEXED")
    sig = tuple(sorted(r["id"] for r in rows))
    if _bm25_cache.get("sig") != sig:
        docs = [Document(page_content=r["document"], metadata=r["cmetadata"]) for r in rows]
        _bm25_cache.update(sig=sig, bm25=BM25Okapi([tokenize(d.page_content) for d in docs]), docs=docs,
                           ids=[r["id"] for r in rows])
        logger.info("[eval/bm25] 규정 청크 BM25 색인: %d건", len(docs))
    return _bm25_cache["bm25"], _bm25_cache["docs"], _bm25_cache["ids"]


def _doc_key(d: Document) -> str:
    m = d.metadata
    return f"{m['doc_id']}_{m['chunk_index']}_{m['content_hash'][:8]}"


# ---------------- 검색 ----------------

def retrieve_vector_only(question: str, k: int) -> list[Document]:
    store = get_vector_store(get_settings().policy_collection)
    return store.similarity_search(question, k=k)


class PolicyRerankOutput(BaseModel):
    ranked: list[int] = Field(description="질문에 답하는 데 필요한 문맥 번호를 관련도 높은 순으로. 무관한 번호는 제외")


RERANK_SYSTEM = """당신은 검색 결과 재정렬기입니다. 질문에 답하는 데 직접 필요한 내용을 담은 문맥 번호를 관련도 순으로 나열하세요.
질문에 규정 코드(예: EXP-305, LV-07, SEC-L3)가 있으면 그 코드가 실제로 적힌 문맥을 가장 앞에 둡니다.
질문이 여러 항목을 묻는 경우(다중 홉) 각 항목의 근거 문맥이 모두 상위에 오도록 합니다."""


def retrieve_hybrid_rerank(question: str, k: int) -> list[Document]:
    s = get_settings()
    bm25, docs, _ = _policy_bm25()
    scores = bm25.get_scores(tokenize(question))
    bm25_rank = [docs[i] for i in scores.argsort()[::-1][:FIRST_STAGE_K] if scores[i] > 0]
    vec_rank = retrieve_vector_only(question, FIRST_STAGE_K)

    # 1단계: 가중치 RRF (코드 질의면 BM25 가중치 상향)
    b = s.model_code_bm25_weight if has_model_code(question) else s.bm25_weight
    pool = {_doc_key(d): d for d in bm25_rank + vec_rank}
    fused = weighted_rrf({"bm25": [_doc_key(d) for d in bm25_rank], "vector": [_doc_key(d) for d in vec_rank]},
                         {"bm25": b, "vector": 1 - b}, s.rrf_k)
    candidates = [pool[h.key] for h in fused[:FIRST_STAGE_K]]

    # 2단계: LLM Re-ranking
    listing = "\n\n".join(f"[{i}] {d.page_content}" for i, d in enumerate(candidates))
    prompt = ChatPromptTemplate.from_messages([("system", RERANK_SYSTEM), ("human", "[질문]\n{q}\n\n[문맥]\n{c}")])
    try:
        out = (prompt | get_llm().with_structured_output(PolicyRerankOutput)).invoke({"q": question, "c": listing})
        order = [i for i in dict.fromkeys(out.ranked) if 0 <= i < len(candidates)]
    except Exception as e:  # 재정렬 실패 시 RRF 순서로 폴백
        logger.warning("[eval/rerank] 실패 -> RRF 순서 사용: %s", e)
        order = []
    order += [i for i in range(len(candidates)) if i not in order]
    return [candidates[i] for i in order[:k]]


# ---------------- 수집 ----------------

def collect_one(item: GoldenQAItem, mode: PipelineMode, k: int) -> CollectedSample:
    try:
        docs = retrieve_vector_only(item.question, k) if mode == "vector_only" else retrieve_hybrid_rerank(item.question, k)
        answer, _ = generate_cited_answer(item.question, docs)
    except ExternalServiceException:
        raise
    except Exception as e:
        raise ExternalServiceException(f"{item.qa_id} 파이프라인 실행 실패: {e}") from e
    return CollectedSample(
        item=item,
        contexts=[d.page_content for d in docs],
        chunk_ids=[_doc_key(d) for d in docs],
        doc_ids=[d.metadata["doc_id"] for d in docs],
        answer=_CITE.sub("", answer).strip(),
    )


def collect(items: list[GoldenQAItem], mode: PipelineMode) -> list[CollectedSample]:
    k = get_settings().eval_top_k
    if mode == "hybrid_rerank":
        _policy_bm25()  # 색인 비어 있으면 여기서 명확한 오류
    with ThreadPoolExecutor(max_workers=6) as ex:
        samples = list(ex.map(lambda it: collect_one(it, mode, k), items))
    for smp in samples:
        logger.info("[collect:%s] %s %s -> %s", mode, smp.item.qa_id, smp.item.query_type, smp.chunk_ids)
    return samples
