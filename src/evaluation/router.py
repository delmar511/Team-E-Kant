from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool

from shared.schemas.response import APIResponse
from src.evaluation import service
from src.evaluation.schemas import (
    DatasetResponse, EvalRunRequest, EvalRunResponse, RegressionRequest, RegressionResponse,
)

router = APIRouter(prefix="/v1/evaluations", tags=["4. RAGAS 평가"])


@router.get("/dataset", response_model=APIResponse[DatasetResponse])
async def get_dataset():
    """질의 유형별 Golden QA 평가셋."""
    return APIResponse.ok(await run_in_threadpool(service.dataset))


@router.post("/run", response_model=APIResponse[EvalRunResponse])
async def run(req: EvalRunRequest):
    """선택한 파이프라인 모드로 수집 -> RAGAS 4대 지표 측정 -> 샘플별 실패 원인 진단."""
    result = await run_in_threadpool(service.run_evaluation, req.mode, req.query_types, req.limit)
    return APIResponse.ok(result, f"{req.mode} 평가가 완료되었습니다.")


@router.post("/regression", response_model=APIResponse[RegressionResponse])
async def regression(req: RegressionRequest):
    """Baseline(vector_only) 대비 Improved(hybrid_rerank) 개선 폭과 회귀 통과 여부."""
    return APIResponse.ok(await run_in_threadpool(service.run_regression, req), "회귀 검증이 완료되었습니다.")
