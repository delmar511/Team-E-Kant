from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Department = Literal["HR", "FINANCE", "IT", "GA"]
ChunkStrategy = Literal["small", "large"]


class PolicyMetadata(BaseModel):
    """PGVector JSONB 에 저장되는 표준 청크 메타데이터."""
    doc_id: str
    title: str
    department: Department
    version: str
    effective_date: str
    source: str = Field(description="원본 파일명")
    section: str = Field(description="청크가 속한 조항 제목")
    chunk_index: int
    chunk_strategy: ChunkStrategy
    content_hash: str = Field(description="청크 본문 SHA-256")


# ---------- /chunks/preview ----------
class ChunkPreviewRequest(BaseModel):
    doc_id: str | None = Field(None, description="미지정 시 전체 문서", examples=["FIN-001"])
    small_chunk_size: int = Field(300, ge=50, le=4000)
    large_chunk_size: int = Field(1000, ge=100, le=8000)
    chunk_overlap_ratio: float = Field(0.15, ge=0, le=0.5)
    sample_count: int = Field(2, ge=1, le=10)


class ChunkSample(BaseModel):
    chunk_index: int
    section: str
    length: int
    content: str


class ChunkStrategyResult(BaseModel):
    chunk_size: int
    chunk_overlap: int
    total_chunks: int
    avg_chunk_length: float
    max_chunk_length: int
    samples: list[ChunkSample]


class ChunkPreviewResponse(BaseModel):
    documents: list[str]
    separators: list[str]
    small: ChunkStrategyResult
    large: ChunkStrategyResult


# ---------- /documents/index ----------
class IndexRequest(BaseModel):
    chunk_strategy: ChunkStrategy = "small"
    doc_ids: list[str] | None = Field(None, description="미지정 시 data/policies 전체")


class DocumentIndexResult(BaseModel):
    doc_id: str
    total_chunks: int
    indexed_chunks: int
    skipped_chunks: int
    deleted_chunks: int


class IndexResponse(BaseModel):
    chunk_strategy: ChunkStrategy
    total_documents: int
    total_chunks: int
    indexed_chunks: int
    skipped_chunks: int
    deleted_chunks: int
    embedding_calls_saved: int = Field(description="해시 일치로 생략한 임베딩 수 (= skipped_chunks)")
    documents: list[DocumentIndexResult]


# ---------- /ask ----------
class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=500, examples=["해외 출장 일비는 얼마인가요?"])
    department: Department | None = Field(None, description="부서 Pre-filter (JSONB $eq)")
    top_k: int = Field(4, ge=1, le=10)
    score_threshold: float = Field(0.3, ge=0.0, le=1.0)


class SourceItem(BaseModel):
    citation_number: int
    doc_id: str
    title: str
    department: str
    section: str
    chunk_index: int
    relevance_score: float
    snippet: str


class AskResponse(BaseModel):
    question: str
    department: str | None
    answer: str
    sources: list[SourceItem]
    retrieved_count: int
    cited_numbers: list[int]


class CitedAnswerOutput(BaseModel):
    """LLM 구조화 출력 (with_structured_output)."""
    answer: str = Field(description="문맥에 근거한 한국어 답변. 각 문장 끝에 근거 번호를 [1], [2] 형식으로 표기")
    cited_numbers: list[int] = Field(description="답변에서 실제로 인용한 문맥 번호 목록. 근거가 없으면 빈 리스트")
