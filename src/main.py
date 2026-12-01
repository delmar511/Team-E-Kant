"""FastAPI 진입점: lifespan(샘플 데이터 생성 + 컬렉션 초기화), 예외 처리기, 라우터 등록.

실행: uv run uvicorn src.main:app --port 8000
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from shared.core.config import get_settings
from shared.core.logger import get_logger, setup_logging
from shared.core.vector_store import fetch_collection_rows, get_raw_db_connection, get_vector_store
from shared.exceptions import register_exception_handlers
from shared.schemas.response import APIResponse
from src.bootstrap.sample_data import ensure_sample_data
from src.chatbot.router import router as chatbot_router
from src.evaluation.router import router as evaluation_router
from src.recommend.router import router as recommend_router

settings = get_settings()
setup_logging(settings.log_level)
logger = get_logger("lifespan")


def _startup() -> dict:
    t0 = time.perf_counter()
    logger.info("=" * 70)
    logger.info("%s 시작", settings.app_name)
    logger.info("LLM: provider=%s model=%s reasoning_effort=%s",
                settings.llm_provider, settings.llm_model, settings.llm_reasoning_effort)
    logger.info("Embedding: provider=%s model=%s", settings.embedding_provider, settings.embedding_model)
    logger.info("VectorStore: backend=%s db=%s", settings.vector_store_backend, settings.masked_db_url())

    # 1) 필수 샘플 파일
    files = ensure_sample_data()

    # 2) DB 연결 확인 (pgvector 백엔드일 때)
    if settings.vector_store_backend == "pgvector":
        conn = get_raw_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT version()")
                logger.info("DB 연결 확인: %s", cur.fetchone()[0].split(",")[0])
        finally:
            conn.close()

    # 3) 컬렉션 초기화 (vector 확장·테이블·컬렉션 행 생성)
    counts = {}
    for name in (settings.policy_collection, settings.product_collection):
        get_vector_store(name)
        counts[name] = len(fetch_collection_rows(name, ("id",)))
        logger.info("컬렉션 준비 완료: %s (저장된 벡터 %d건)", name, counts[name])

    logger.info("lifespan 초기화 완료 (%.2fs)", time.perf_counter() - t0)
    logger.info("=" * 70)
    return {"files": files, "collections": counts}


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.startup = await run_in_threadpool(_startup)
    yield
    logger.info("서버 종료: 리소스 정리 완료")


app = FastAPI(
    title=settings.app_name,
    description="공통 인프라 · 사내 규정 챗봇 · 하이브리드 상품 추천 · RAGAS 평가",
    version="1.0.0",
    lifespan=lifespan,
)
register_exception_handlers(app)
app.include_router(chatbot_router)
app.include_router(recommend_router)
app.include_router(evaluation_router)


class HealthData(BaseModel):
    status: str
    llm_model: str
    vector_store_backend: str
    collections: dict[str, int]


@app.get("/health", response_model=APIResponse[HealthData], tags=["1. 공통"])
async def health():
    counts = {n: len(await run_in_threadpool(fetch_collection_rows, n, ("id",)))
              for n in (settings.policy_collection, settings.product_collection)}
    return APIResponse.ok(HealthData(status="ok", llm_model=settings.llm_model,
                                     vector_store_backend=settings.vector_store_backend, collections=counts))
