from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool

from shared.schemas.response import APIResponse
from src.chatbot import indexer, service
from src.chatbot.schemas import (
    AskRequest, AskResponse, ChunkPreviewRequest, ChunkPreviewResponse, IndexRequest, IndexResponse,
)

router = APIRouter(prefix="/v1/chatbot", tags=["2. 사내 규정 챗봇"])


@router.post("/chunks/preview", response_model=APIResponse[ChunkPreviewResponse])
async def preview_chunks(req: ChunkPreviewRequest):
    """small / large chunk_size 별 분할 결과(청크 수, 샘플) 비교."""
    return APIResponse.ok(await run_in_threadpool(service.preview_chunks, req), "청킹 비교 결과입니다.")


@router.post("/documents/index", response_model=APIResponse[IndexResponse])
async def index_documents(req: IndexRequest):
    """SHA-256 해시 대조로 신규·변경 청크만 PGVector 에 적재."""
    result = await run_in_threadpool(indexer.index_documents, req.chunk_strategy, req.doc_ids)
    return APIResponse.ok(result, "증분 인덱싱이 완료되었습니다.")


@router.post("/ask", response_model=APIResponse[AskResponse])
async def ask(req: AskRequest):
    """부서 Pre-filter + 임계치 검색 후 인용 번호가 달린 답변과 실제 인용 출처 반환."""
    return APIResponse.ok(await run_in_threadpool(service.ask, req))
