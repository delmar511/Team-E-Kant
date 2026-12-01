"""전역 설정 (pydantic-settings).

모든 값은 환경변수 / .env 로 덮어쓸 수 있다. 호출부는 `get_settings()` 만 사용하고,
LLM 제공자·임베딩·벡터 스토어 백엔드 교체는 환경변수 변경만으로 이루어진다.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 시스템 환경변수에 남아 있는 오래된 키보다 프로젝트 .env 를 우선한다.
load_dotenv(PROJECT_ROOT / ".env", override=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    # --- 앱 ---
    app_name: str = "Enterprise RAG Platform"
    log_level: str = "INFO"

    # --- LLM ---
    llm_provider: Literal["openai", "anthropic"] = "openai"
    llm_model: str = "gpt-5-mini"
    llm_reasoning_effort: Literal["minimal", "low", "medium", "high"] = "low"
    llm_timeout_sec: int = 120
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    # --- 임베딩 ---
    embedding_provider: Literal["openai"] = "openai"
    embedding_model: str = "text-embedding-3-small"

    # --- 벡터 스토어 / DB ---
    vector_store_backend: Literal["pgvector", "inmemory"] = "pgvector"
    database_url: str = "postgresql://rag:rag@localhost:5435/rag"
    policy_collection: str = "policy_documents"
    product_collection: str = "korean_products"

    # --- 데이터 경로 ---
    data_dir: Path = PROJECT_ROOT / "data"

    # --- 과제 2: 사내 규정 챗봇 ---
    small_chunk_size: int = 300
    small_chunk_overlap: int = 50
    large_chunk_size: int = 1000
    large_chunk_overlap: int = 150
    retriever_k: int = 4
    score_threshold: float = 0.3

    # --- 과제 3: 하이브리드 추천 ---
    catalog_batch_size: int = 100
    rrf_k: int = 60
    bm25_weight: float = 0.5
    vector_weight: float = 0.5
    # 질의에 모델코드가 있으면 BM25 쪽 가중치를 올린다 (정확 일치 우선)
    model_code_bm25_weight: float = 0.8
    # 질의 모델코드와 상품 모델코드가 일치할 때의 세 번째 RRF 신호 가중치
    model_code_match_weight: float = 1.0
    hybrid_candidate_k: int = 30

    # --- 과제 4: RAGAS 평가 ---
    eval_top_k: int = 3
    eval_threshold_context_precision: float = 0.7
    eval_threshold_context_recall: float = 0.7
    eval_threshold_faithfulness: float = 0.7
    # answer_relevancy 는 임베딩 코사인 기반이라 한국어에서 값이 압축된다
    # (text-embedding-3-small 기준 같은 뜻 0.4~0.75, 무관한 문장 0.1~0.2) -> 0.5 로 보정
    eval_threshold_answer_relevancy: float = 0.5
    regression_tolerance: float = 0.02

    # ---- 파생 값 ----
    @property
    def policy_dir(self) -> Path:
        return self.data_dir / "policies"

    @property
    def products_path(self) -> Path:
        return self.data_dir / "korean_products.json"

    @property
    def golden_qa_path(self) -> Path:
        return self.data_dir / "golden_qa.json"

    @property
    def sqlalchemy_url(self) -> str:
        """PGVector(SQLAlchemy + psycopg3) 용 연결 문자열.

        postgres:// · postgresql:// · postgresql+psycopg2:// 어느 형식이 와도
        postgresql+psycopg:// 로 변환한다.
        """
        return "postgresql+psycopg://" + _strip_scheme(self.database_url)

    @property
    def psycopg_url(self) -> str:
        """psycopg.connect() 용 순수 libpq 연결 문자열."""
        return "postgresql://" + _strip_scheme(self.database_url)

    def masked_db_url(self) -> str:
        rest = _strip_scheme(self.database_url)
        if "@" in rest:
            cred, host = rest.split("@", 1)
            user = cred.split(":", 1)[0]
            rest = f"{user}:***@{host}"
        return "postgresql://" + rest


def _strip_scheme(url: str) -> str:
    return url.split("://", 1)[1] if "://" in url else url


@lru_cache
def get_settings() -> Settings:
    return Settings()
