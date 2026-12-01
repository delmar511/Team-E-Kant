"""활동 로그 기반 이원화 Query Rewrite -> 하이브리드 후보 -> 2단계 Re-ranking."""
from __future__ import annotations

from langchain_core.prompts import ChatPromptTemplate

from shared.core.logger import get_logger
from shared.core.vector_store import get_llm
from shared.exceptions import ExternalServiceException
from src.recommend.catalog import product_lookup
from src.recommend.hybrid import FusedHit, build_filter, hybrid_search
from src.recommend.schemas import (
    PersonalizedRequest, PersonalizedResponse, RawProduct, Recommendation, RerankOutput,
    RewrittenQueryOutput, UserActivityLog,
)

logger = get_logger(__name__)

# ---------------- 1. 활동 로그 요약 ----------------

def _fmt(p: RawProduct) -> str:
    return f"{p.name} [{p.model_code}, {p.price:,}원]"


def summarize_activity(log: UserActivityLog) -> str:
    idx = product_lookup()

    def resolve(refs: list[str]) -> list[str]:
        out = []
        for r in refs:
            p = idx.get(r.strip().upper())
            out.append(_fmt(p) if p else f"{r}(카탈로그에 없음)")
        return out

    lines = []
    if log.viewed_products:
        lines.append("최근 조회: " + "; ".join(resolve(log.viewed_products)))
    if log.cart_products:
        lines.append("장바구니: " + "; ".join(resolve(log.cart_products)))
    if log.purchased_products:
        lines.append("구매 이력: " + "; ".join(resolve(log.purchased_products)))
    if log.search_keywords:
        lines.append("검색어: " + ", ".join(log.search_keywords))
    if log.review_notes:
        lines.append("리뷰 활동: " + " / ".join(log.review_notes))
    return "\n".join(lines) or "활동 이력 없음"


# ---------------- 2. 이원화 Query Rewrite ----------------
REWRITE_SYSTEM = """당신은 PC·노트북 쇼핑몰의 검색 질의 변환기입니다.
고객의 현재 요청과 쇼핑 활동 로그를 분석해 두 종류의 질의로 나눕니다.
- keyword_query: BM25 키워드 검색용. 모델코드(하이픈 포함 그대로), CPU 코드(I7, R7 등), GPU 번호(4070 등), 용량(32GB) 같은 정확 일치 토큰만 공백으로 나열합니다. 조사·형용사 금지.
- semantic_query: 벡터 검색용. 사용 목적, 선호(가벼움, 발열, 화면 등)와 맥락을 담은 자연어 한 문장.
요구 CPU/GPU/RAM 은 고객이 명시했거나 활동 로그로 강하게 추정될 때만 채우고, 아니면 null 로 둡니다.
CPU 코드 표기: I5/I7/I9(인텔), R5/R7/R9(AMD 라이젠), U5/U7(인텔 울트라), M4(ARM). GPU: 4050/4060/4070/4080, 내장 그래픽은 IG.
모델코드 형식은 {{브랜드}}-{{시리즈}}-{{CPU}}-{{GPU}}-{{RAM}}G 이며 베이스 모델은 앞 두 마디(예: ZEN-G15)입니다."""
REWRITE_HUMAN = "[고객 요청]\n{query}\n\n[활동 로그]\n{activity}"


def rewrite_query(query: str, activity: str) -> RewrittenQueryOutput:
    prompt = ChatPromptTemplate.from_messages([("system", REWRITE_SYSTEM), ("human", REWRITE_HUMAN)])
    try:
        out = (prompt | get_llm().with_structured_output(RewrittenQueryOutput)).invoke(
            {"query": query, "activity": activity})
    except Exception as e:
        raise ExternalServiceException(f"질의 변환 실패: {e}") from e
    logger.info("[rewrite] keyword=%r | semantic=%r | cpu=%s gpu=%s ram>=%s base=%s cat=%s budget=%s",
                out.keyword_query, out.semantic_query, out.required_cpu, out.required_gpu, out.min_ram_gb,
                out.preferred_base_model, out.category, out.max_price)
    return out


# ---------------- 3-1. 1단계 Re-ranking: 파생 모델 스펙 교차 검증 ----------------

def spec_match_score(p: RawProduct, rq: RewrittenQueryOutput) -> float:
    """모델코드 구성요소와 요구 조건을 직접 대조 (0~1). 라인업 일치도 가산."""
    parts = p.model_code.upper().split("-")  # [브랜드, 시리즈, CPU, GPU, RAM]
    cpu_code, gpu_code = parts[2], parts[3]
    checks, score = 0, 0.0
    if rq.required_cpu:
        checks += 1
        score += 1.0 if cpu_code == rq.required_cpu.upper() else 0.0
    if rq.required_gpu:
        checks += 1
        g = rq.required_gpu.upper().replace("RTX", "").strip()
        score += 1.0 if gpu_code == g else 0.0
    if rq.min_ram_gb:
        checks += 1
        score += 1.0 if p.ram_gb == rq.min_ram_gb else (0.5 if p.ram_gb > rq.min_ram_gb else 0.0)
    if rq.preferred_base_model:
        checks += 1
        score += 1.0 if p.base_model.upper() == rq.preferred_base_model.upper() else 0.0
    return round(score / checks, 3) if checks else 0.0


# ---------------- 3-2. 2단계 Re-ranking: LLM 정밀 검증 + 스펙 압축 + 사유 ----------------
RERANK_SYSTEM = """당신은 PC·노트북 추천 전문가입니다. 후보 상품을 고객 요구조건과 교차 검증하여 상위 {top_k}개를 고르고 순서를 정합니다.
규칙:
1. 같은 라인업의 파생 모델은 CPU·GPU·RAM 이 고객 요구와 정확히 일치하는 모델을 가장 위에 둡니다. 예산을 넘는 후보는 제외합니다.
2. one_line_spec: 'CPU / GPU / RAM / SSD / 화면 / 무게' 형식의 한 줄. 마케팅 문구·형용사 없이 사양 값만 씁니다. 예: 'Ryzen7 8845HS / RTX 4070 / 32GB / 1TB / 15.6" / 2.4kg'
3. reason: 고객 활동 로그의 구체적 항목(조회·장바구니 모델코드, 검색어, 리뷰 메모)을 직접 언급하고, 후보의 리뷰 내용을 근거로 1~2문장으로 씁니다.
4. candidate_index 는 반드시 아래 후보 목록의 번호만 사용합니다."""
RERANK_HUMAN = """[고객 요청]
{query}

[변환된 의도] {intent}
요구 CPU={cpu}, GPU={gpu}, 최소 RAM={ram}, 관심 라인업={base}, 예산={budget}

[활동 로그]
{activity}

[후보 목록]
{candidates}"""


def _candidate_line(i: int, p: RawProduct) -> str:
    disp = f'{p.display_inch}"' if p.display_inch else "-"
    return (f"[{i}] {p.model_code} | {p.name} | {p.price:,}원 | CPU {p.cpu} | GPU {p.gpu} | RAM {p.ram_gb}GB | "
            f"SSD {p.storage_gb}GB | 화면 {disp} | {p.weight_kg}kg | 평점 {p.rating} | 리뷰: {' / '.join(p.reviews)}")


def fallback_spec(p: RawProduct) -> str:
    disp = f' / {p.display_inch}"' if p.display_inch else ""
    return f"{p.cpu} / {p.gpu} / {p.ram_gb}GB / {p.storage_gb}GB{disp} / {p.weight_kg}kg"


def llm_rerank(query: str, rq: RewrittenQueryOutput, activity: str, cands: list[RawProduct],
               top_k: int, budget: int | None) -> RerankOutput:
    prompt = ChatPromptTemplate.from_messages([("system", RERANK_SYSTEM), ("human", RERANK_HUMAN)])
    try:
        return (prompt | get_llm().with_structured_output(RerankOutput)).invoke({
            "top_k": top_k, "query": query, "intent": rq.intent_summary, "cpu": rq.required_cpu,
            "gpu": rq.required_gpu, "ram": rq.min_ram_gb, "base": rq.preferred_base_model,
            "budget": f"{budget:,}원" if budget else "제한 없음", "activity": activity,
            "candidates": "\n".join(_candidate_line(i, p) for i, p in enumerate(cands)),
        })
    except Exception as e:
        raise ExternalServiceException(f"Re-ranking 실패: {e}") from e


# ---------------- 파이프라인 ----------------

def recommend(req: PersonalizedRequest) -> PersonalizedResponse:
    idx = product_lookup()
    activity = summarize_activity(req.activity_log)
    rq = rewrite_query(req.query, activity)

    # 요청에 명시된 필터가 LLM 추정보다 우선
    category = req.category or rq.category
    budget = req.max_price if req.max_price is not None else rq.max_price
    fused, _ = hybrid_search(rq.keyword_query, rq.semantic_query, category=category, max_price=budget,
                             n_candidates=max(req.candidate_k * 2, 20))
    if not fused and category:  # 추정 카테고리가 과했으면 카테고리 없이 재시도
        logger.info("[personalized] 후보 0건 -> 카테고리 필터 해제 후 재검색")
        category = req.category
        fused, _ = hybrid_search(rq.keyword_query, rq.semantic_query, category=category, max_price=budget,
                                 n_candidates=max(req.candidate_k * 2, 20))

    rrf = {h.key: h.score for h in fused}
    products = [idx[h.key] for h in fused if h.key in idx]

    # 1단계: 스펙 교차 검증 점수로 안정 정렬 (동점은 RRF 순서 유지)
    scored = [(spec_match_score(p, rq), p) for p in products]
    stage1 = [p for _, p in sorted(scored, key=lambda t: t[0], reverse=True)][: req.candidate_k]
    spec_scores = {p.product_id: s for s, p in scored}
    logger.info("[rerank-1] %s", [(p.model_code, spec_scores[p.product_id]) for p in stage1[:5]])

    recs: list[Recommendation] = []
    if stage1:
        out = llm_rerank(req.query, rq, activity, stage1, req.top_k, budget)
        used: set[int] = set()
        for item in out.ranked:
            i = item.candidate_index
            # 인덱스 매핑 검증: 범위 밖·중복 번호는 버린다
            if not (0 <= i < len(stage1)) or i in used:
                logger.warning("[rerank-2] 잘못된 candidate_index %s 무시", i)
                continue
            used.add(i)
            p = stage1[i]
            if budget is not None and p.price > budget:
                continue
            spec = item.one_line_spec.strip()
            recs.append(Recommendation(
                rank=len(recs) + 1, product_id=p.product_id, name=p.name, model_code=p.model_code,
                category=p.category, price=p.price,
                one_line_spec=spec if 0 < len(spec) <= 90 else fallback_spec(p),
                reason=item.reason.strip(), spec_match_score=spec_scores[p.product_id],
                rrf_score=round(rrf.get(p.product_id, 0.0), 6),
            ))
            if len(recs) >= req.top_k:
                break
        # LLM 이 top_k 보다 적게 골랐으면 1단계 순서로 채움
        for i, p in enumerate(stage1):
            if len(recs) >= req.top_k:
                break
            if i not in used:
                recs.append(Recommendation(
                    rank=len(recs) + 1, product_id=p.product_id, name=p.name, model_code=p.model_code,
                    category=p.category, price=p.price, one_line_spec=fallback_spec(p),
                    reason="요구 사양과의 일치도 기준으로 보충된 후보입니다.",
                    spec_match_score=spec_scores[p.product_id], rrf_score=round(rrf.get(p.product_id, 0.0), 6)))
    logger.info("[rerank-2] 최종 %s", [r.model_code for r in recs])

    return PersonalizedResponse(
        user_id=req.activity_log.user_id, rewritten=rq, applied_filters=build_filter(category, budget),
        activity_summary=activity, candidate_count=len(products),
        stage1_order=[p.model_code for p in stage1[:5]], recommendations=recs,
    )
