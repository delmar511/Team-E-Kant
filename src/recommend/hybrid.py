"""BM25(rank_bm25) + PGVector 코사인 검색을 가중치 RRF 로 결합."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from rank_bm25 import BM25Okapi

from shared.core.config import get_settings
from shared.core.logger import get_logger
from shared.core.vector_store import fetch_collection_rows, get_vector_store
from shared.exceptions import ExternalServiceException, InvalidRequestException
from src.recommend.catalog import load_products
from src.recommend.schemas import RawProduct
from src.recommend.tokenizer import MODEL_CODE_RE, has_model_code, tokenize

logger = get_logger(__name__)


@dataclass
class FusedHit:
    key: str
    score: float
    ranks: dict[str, int] = field(default_factory=dict)


def weighted_rrf(rankings: dict[str, list[str]], weights: dict[str, float], k: int = 60) -> list[FusedHit]:
    """RRF(d) = Σ_i  w_i / (k + rank_i(d)),  rank 는 1부터. 한쪽 목록에만 있으면 그쪽 항만 더한다."""
    fused: dict[str, FusedHit] = {}
    for name, ranked in rankings.items():
        w = weights.get(name, 1.0)
        for r, key in enumerate(ranked, start=1):
            hit = fused.setdefault(key, FusedHit(key=key, score=0.0))
            hit.score += w / (k + r)
            hit.ranks[name] = r
    return sorted(fused.values(), key=lambda h: h.score, reverse=True)


# ---------------- BM25 ----------------
def _bm25_text(p: RawProduct) -> str:
    return " ".join([p.name, p.model_code, p.base_model, p.category, p.brand, p.cpu, p.gpu,
                     f"{p.ram_gb}GB", f"RAM{p.ram_gb}", p.description, *p.reviews])


@lru_cache(maxsize=1)
def _bm25_index() -> tuple[BM25Okapi, tuple[RawProduct, ...]]:
    products = load_products()
    corpus = [tokenize(_bm25_text(p)) for p in products]
    logger.info("[bm25] 색인 생성: %d건", len(products))
    return BM25Okapi(corpus), products


def _passes(p: RawProduct, category: str | None, max_price: int | None) -> bool:
    return (category is None or p.category == category) and (max_price is None or p.price <= max_price)


def bm25_search(query: str, n: int, category: str | None = None, max_price: int | None = None) -> list[str]:
    bm25, products = _bm25_index()
    scores = bm25.get_scores(tokenize(query))
    # BM25 쪽도 같은 조건으로 Pre-filtering (벡터 JSONB 필터와 동일한 후보 공간)
    mask = np.array([_passes(p, category, max_price) for p in products])
    scores = np.where(mask, scores, -np.inf)
    order = np.argsort(-scores)[:n]
    return [products[i].product_id for i in order if np.isfinite(scores[i]) and scores[i] > 0]


# ---------------- Vector ----------------
def build_filter(category: str | None, max_price: int | None) -> dict | None:
    conds = []
    if category:
        conds.append({"category": {"$eq": category}})
    if max_price is not None:
        conds.append({"price": {"$lte": max_price}})
    if not conds:
        return None
    return conds[0] if len(conds) == 1 else {"$and": conds}


def vector_search(query: str, n: int, category: str | None = None, max_price: int | None = None) -> list[str]:
    store = get_vector_store(get_settings().product_collection)
    try:
        docs = store.similarity_search(query, k=n, filter=build_filter(category, max_price))
    except Exception as e:
        raise ExternalServiceException(f"벡터 검색 실패: {e}") from e
    return [d.metadata["product_id"] for d in docs]


def model_code_match(query: str, candidate_ids: list[str]) -> list[str]:
    """질의 속 모델코드와 상품 모델코드의 일치 순위 목록 (RRF 의 세 번째 신호).

    완전 일치(전체 일련번호) 상품이 먼저, 접두 일치(베이스 모델·부분 일련번호) 상품이 그 뒤에 온다.
    후보는 BM25 결과(이미 Pre-filter 적용) 순서를 유지한다.
    """
    codes = [c.upper() for c in MODEL_CODE_RE.findall(query) if has_model_code(c)]
    if not codes:
        return []
    by_id = {p.product_id: p for p in load_products()}
    exact, prefix = [], []
    for pid in candidate_ids:
        mc = by_id[pid].model_code.upper()
        if mc in codes:
            exact.append(pid)
        elif any(mc.startswith(c + "-") for c in codes):
            prefix.append(pid)
    return exact + prefix


_catalog_checked = False


def ensure_catalog_synced() -> None:
    global _catalog_checked
    if _catalog_checked:
        return
    if not fetch_collection_rows(get_settings().product_collection, ("id",)):
        raise InvalidRequestException("상품 카탈로그가 비어 있습니다. 먼저 POST /v1/recommend/catalog/sync 를 호출하세요.",
                                      code="CATALOG_NOT_SYNCED")
    _catalog_checked = True


def resolve_weights(query: str, bm25_w: float | None, vec_w: float | None) -> tuple[dict[str, float], bool]:
    s = get_settings()
    code = has_model_code(query)
    if bm25_w is None and vec_w is None:
        b = s.model_code_bm25_weight if code else s.bm25_weight
        return {"bm25": b, "vector": round(1 - b, 4)}, code
    b = bm25_w if bm25_w is not None else 1 - (vec_w or 0)
    v = vec_w if vec_w is not None else 1 - b
    return {"bm25": b, "vector": v}, code


def hybrid_search(
    keyword_query: str, semantic_query: str | None = None, *, category: str | None = None,
    max_price: int | None = None, n_candidates: int | None = None,
    bm25_weight: float | None = None, vector_weight: float | None = None,
) -> tuple[list[FusedHit], dict]:
    """키워드 질의는 BM25 로, 시맨틱 질의는 벡터로 보낸 뒤 RRF 결합."""
    ensure_catalog_synced()
    s = get_settings()
    n = n_candidates or s.hybrid_candidate_k
    semantic_query = semantic_query or keyword_query
    weights, code = resolve_weights(keyword_query, bm25_weight, vector_weight)

    bm25_ids = bm25_search(keyword_query, n, category, max_price)
    vec_ids = vector_search(semantic_query, n, category, max_price)
    rankings = {"bm25": bm25_ids, "vector": vec_ids}
    code_ids = model_code_match(keyword_query, bm25_ids)
    if code_ids:
        rankings["model_code"] = code_ids
        weights = {**weights, "model_code": s.model_code_match_weight}
    fused = weighted_rrf(rankings, weights, s.rrf_k)
    logger.info("[hybrid] q=%r code=%s w=%s filter=%s bm25=%d vec=%d top3=%s", keyword_query, code, weights,
                build_filter(category, max_price), len(bm25_ids), len(vec_ids),
                [(h.key, round(h.score, 5), h.ranks) for h in fused[:3]])
    info = {"weights": weights, "model_code_detected": code, "bm25_candidates": len(bm25_ids),
            "vector_candidates": len(vec_ids), "filters": build_filter(category, max_price)}
    return fused, info
