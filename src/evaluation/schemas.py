from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

QueryType = Literal["exact_keyword", "single_hop", "multi_hop"]
PipelineMode = Literal["vector_only", "hybrid_rerank"]
FailureType = Literal[
    "PASS", "RETRIEVAL_FAILURE", "RANKING_FAILURE", "HALLUCINATION", "ANSWER_RELEVANCY_FAILURE", "METRIC_MISSING",
]
METRICS = ("context_precision", "context_recall", "faithfulness", "answer_relevancy")


class GoldenQAItem(BaseModel):
    qa_id: str
    query_type: QueryType
    question: str
    ground_truth: str
    source_doc_ids: list[str]


class DatasetResponse(BaseModel):
    total: int
    by_query_type: dict[str, int]
    items: list[GoldenQAItem]


class EvalRunRequest(BaseModel):
    mode: PipelineMode = "vector_only"
    query_types: list[QueryType] | None = Field(None, description="미지정 시 전체 유형")
    limit: int | None = Field(None, ge=1, le=100)


class MetricScores(BaseModel):
    context_precision: float | None = None
    context_recall: float | None = None
    faithfulness: float | None = None
    answer_relevancy: float | None = None


class Diagnosis(BaseModel):
    primary_failure: FailureType
    failure_types: list[FailureType]
    prescriptions: list[str]


class SampleResult(BaseModel):
    qa_id: str
    query_type: QueryType
    question: str
    answer: str
    ground_truth: str
    retrieved_chunks: list[str] = Field(description="검색된 청크 ID (순위순)")
    source_hit: bool = Field(description="정답 문서가 검색 결과에 포함되었는지")
    scores: MetricScores
    diagnosis: Diagnosis


class EvalSummary(BaseModel):
    mode: PipelineMode
    sample_count: int
    averages: MetricScores
    nan_counts: dict[str, int]
    averages_by_query_type: dict[str, MetricScores]
    failure_counts: dict[str, int]
    dominant_failure: FailureType
    mode_prescriptions: list[str]


class EvalRunResponse(BaseModel):
    summary: EvalSummary
    thresholds: dict[str, float]
    samples: list[SampleResult]
    elapsed_sec: float
    saved_to: str | None = None


class RegressionRequest(BaseModel):
    query_types: list[QueryType] | None = None
    limit: int | None = Field(None, ge=1, le=100)
    tolerance: float | None = Field(None, ge=0, le=0.5, description="지표별 허용 하락폭 (기본 설정값)")
    reuse_latest_runs: bool = Field(False, description="True 면 results/evaluations 의 최근 /run 결과를 재사용")


class RegressionResponse(BaseModel):
    baseline_vector_only: EvalSummary
    improved_hybrid_rerank: EvalSummary
    improvement_delta: dict[str, float]
    improvement_delta_by_query_type: dict[str, dict[str, float]]
    regressed_metrics: list[str]
    regression_passed: bool
    criteria: str
    elapsed_sec: float
