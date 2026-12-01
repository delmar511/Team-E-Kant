from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal["게이밍노트북", "노트북", "데스크탑", "미니PC", "태블릿"]


class KoreanProductMetadata(BaseModel):
    """PGVector JSONB 에 저장하는 상품 메타데이터 (본문은 page_content)."""
    product_id: str
    name: str
    brand: str
    category: Category
    model_code: str
    base_model: str
    price: int = Field(ge=0)
    cpu: str
    gpu: str
    ram_gb: int
    storage_gb: int
    display_inch: float
    weight_kg: float
    release_year: int
    rating: float
    review_count: int


class RawProduct(KoreanProductMetadata):
    """data/korean_products.json 한 행 (본문 재료 포함)."""
    description: str
    reviews: list[str] = []


# ---------- /catalog/sync ----------
class CatalogSyncResponse(BaseModel):
    total_in_file: int
    valid_products: int
    invalid_rows: int
    duplicate_in_file: int
    skipped_existing: int
    inserted: int
    batch_size: int
    batches: int
    elapsed_sec: float


# ---------- /search/hybrid ----------
class HybridSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=300, examples=["ZEN-G15-R7-4070-32G"])
    category: Category | None = None
    max_price: int | None = Field(None, ge=0, description="최대 예산 (JSONB $lte)")
    top_k: int = Field(5, ge=1, le=50)
    bm25_weight: float | None = Field(None, ge=0, le=1, description="미지정 시 자동 (모델코드 질의면 상향)")
    vector_weight: float | None = Field(None, ge=0, le=1)


class HybridHit(BaseModel):
    rank: int
    product_id: str
    name: str
    model_code: str
    category: str
    price: int
    cpu: str
    gpu: str
    ram_gb: int
    rrf_score: float
    bm25_rank: int | None
    vector_rank: int | None
    model_code_rank: int | None = None


class HybridSearchResponse(BaseModel):
    query: str
    query_tokens: list[str]
    model_code_detected: bool
    weights: dict[str, float]
    filters: dict | None
    bm25_candidates: int
    vector_candidates: int
    results: list[HybridHit]


# ---------- /personalized ----------
class UserActivityLog(BaseModel):
    user_id: str
    viewed_products: list[str] = Field(default_factory=list, description="product_id 또는 model_code")
    search_keywords: list[str] = Field(default_factory=list)
    cart_products: list[str] = Field(default_factory=list)
    purchased_products: list[str] = Field(default_factory=list)
    review_notes: list[str] = Field(default_factory=list, description="작성/열람한 리뷰 메모")


class PersonalizedRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    activity_log: UserActivityLog
    category: Category | None = None
    max_price: int | None = Field(None, ge=0)
    top_k: int = Field(3, ge=1, le=10)
    candidate_k: int = Field(12, ge=3, le=30)


class RewrittenQueryOutput(BaseModel):
    """LLM 이원화 질의 변환 결과."""
    keyword_query: str = Field(description="BM25용: 모델코드·CPU/GPU 코드·용량 등 핵심 토큰만 공백으로 나열 (예: 'ZEN-G15 R7 4070 32GB')")
    semantic_query: str = Field(description="벡터 검색용: 사용 목적·선호를 담은 자연어 한 문장")
    category: Category | None = Field(None, description="추정 카테고리")
    max_price: int | None = Field(None, description="추정 최대 예산(원). 근거 없으면 null")
    required_cpu: str | None = Field(None, description="요구 CPU 코드: I5/I7/I9/R5/R7/R9/U5/U7/M4 중 하나 또는 null")
    required_gpu: str | None = Field(None, description="요구 GPU 코드: 4050/4060/4070/4080/IG 중 하나 또는 null")
    min_ram_gb: int | None = Field(None, description="요구 최소 RAM(GB)")
    preferred_base_model: str | None = Field(None, description="활동 로그상 관심 라인업 베이스 모델 (예: ZEN-G15)")
    intent_summary: str = Field(description="고객 의도 한 줄 요약")


class RerankItem(BaseModel):
    candidate_index: int = Field(description="후보 목록의 번호 (0부터)")
    one_line_spec: str = Field(description="'CPU / GPU / RAM / SSD / 화면 / 무게' 형식 1줄 하드웨어 요약, 수식어 금지")
    reason: str = Field(description="고객 활동 로그(조회·장바구니·검색·리뷰)를 구체적으로 연결한 1~2문장 추천 사유")


class RerankOutput(BaseModel):
    ranked: list[RerankItem] = Field(description="추천 순서대로 정렬된 상위 후보")


class Recommendation(BaseModel):
    rank: int
    product_id: str
    name: str
    model_code: str
    category: str
    price: int
    one_line_spec: str
    reason: str
    spec_match_score: float
    rrf_score: float


class PersonalizedResponse(BaseModel):
    user_id: str
    rewritten: RewrittenQueryOutput
    applied_filters: dict | None
    activity_summary: str
    candidate_count: int
    stage1_order: list[str] = Field(description="1단계(스펙 교차검증) 재정렬 후 상위 후보 모델코드")
    recommendations: list[Recommendation]
