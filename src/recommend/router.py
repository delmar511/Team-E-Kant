from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool

from shared.schemas.response import APIResponse
from src.recommend import catalog, personalized
from src.recommend.catalog import product_lookup
from src.recommend.hybrid import hybrid_search
from src.recommend.schemas import (
    CatalogSyncResponse, HybridHit, HybridSearchRequest, HybridSearchResponse, PersonalizedRequest,
    PersonalizedResponse,
)
from src.recommend.tokenizer import tokenize

router = APIRouter(prefix="/v1/recommend", tags=["3. 하이브리드 상품 추천"])


@router.post("/catalog/sync", response_model=APIResponse[CatalogSyncResponse])
async def sync_catalog():
    """data/korean_products.json 을 100건 배치로 증분 적재 (기존 ID 스킵)."""
    return APIResponse.ok(await run_in_threadpool(catalog.sync_catalog), "카탈로그 동기화가 완료되었습니다.")


def _hybrid(req: HybridSearchRequest) -> HybridSearchResponse:
    fused, info = hybrid_search(req.query, category=req.category, max_price=req.max_price,
                                bm25_weight=req.bm25_weight, vector_weight=req.vector_weight)
    idx = product_lookup()
    hits = []
    for h in fused[: req.top_k]:
        p = idx[h.key]
        hits.append(HybridHit(rank=len(hits) + 1, product_id=p.product_id, name=p.name, model_code=p.model_code,
                              category=p.category, price=p.price, cpu=p.cpu, gpu=p.gpu, ram_gb=p.ram_gb,
                              rrf_score=round(h.score, 6), bm25_rank=h.ranks.get("bm25"),
                              vector_rank=h.ranks.get("vector"), model_code_rank=h.ranks.get("model_code")))
    return HybridSearchResponse(query=req.query, query_tokens=tokenize(req.query), results=hits, **info)


@router.post("/search/hybrid", response_model=APIResponse[HybridSearchResponse])
async def search_hybrid(req: HybridSearchRequest):
    """BM25 + PGVector 가중치 RRF 하이브리드 검색 (카테고리 $eq, 예산 $lte Pre-filter)."""
    return APIResponse.ok(await run_in_threadpool(_hybrid, req))


@router.post("/personalized", response_model=APIResponse[PersonalizedResponse])
async def recommend_personalized(req: PersonalizedRequest):
    """활동 로그 기반 이원화 질의 변환 -> 하이브리드 검색 -> 2단계 Re-ranking."""
    return APIResponse.ok(await run_in_threadpool(personalized.recommend, req))
