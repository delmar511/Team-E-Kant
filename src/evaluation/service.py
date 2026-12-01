from __future__ import annotations

import json
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from statistics import mean

from shared.core.config import PROJECT_ROOT, get_settings
from shared.core.logger import get_logger
from shared.exceptions import DataSourceException, NotFoundException
from src.evaluation.diagnosis import diagnose, summarize_failures, thresholds
from src.evaluation.pipelines import collect
from src.evaluation.ragas_runner import run_ragas
from src.evaluation.schemas import (
    METRICS, DatasetResponse, EvalRunResponse, EvalSummary, GoldenQAItem, MetricScores, PipelineMode,
    QueryType, RegressionRequest, RegressionResponse, SampleResult,
)

logger = get_logger(__name__)
RESULTS_DIR = PROJECT_ROOT / "results" / "evaluations"


def load_golden_qa(query_types: list[QueryType] | None = None, limit: int | None = None) -> list[GoldenQAItem]:
    path = get_settings().golden_qa_path
    if not path.exists():
        raise DataSourceException(f"Golden QA 파일이 없습니다: {path}")
    items = [GoldenQAItem.model_validate(x) for x in json.loads(path.read_text(encoding="utf-8"))]
    if query_types:
        items = [i for i in items if i.query_type in query_types]
    if limit:
        items = items[:limit]
    if not items:
        raise NotFoundException("조건에 맞는 평가 문항이 없습니다.")
    return items


def dataset() -> DatasetResponse:
    items = load_golden_qa()
    return DatasetResponse(total=len(items), by_query_type=dict(Counter(i.query_type for i in items)), items=items)


def _avg(scores: list[MetricScores]) -> MetricScores:
    out = {}
    for m in METRICS:
        vals = [getattr(s, m) for s in scores if getattr(s, m) is not None]
        out[m] = round(mean(vals), 4) if vals else None
    return MetricScores(**out)


def run_evaluation(mode: PipelineMode, query_types=None, limit=None, save: bool = True) -> EvalRunResponse:
    t0 = time.perf_counter()
    items = load_golden_qa(query_types, limit)
    logger.info("[eval] mode=%s 문항 %d개 수집 시작", mode, len(items))
    samples = collect(items, mode)
    scores = run_ragas([s.item.question for s in samples], [s.answer for s in samples],
                       [s.contexts for s in samples], [s.item.ground_truth for s in samples])

    results = []
    for smp, sc in zip(samples, scores):
        d = diagnose(sc)
        results.append(SampleResult(
            qa_id=smp.item.qa_id, query_type=smp.item.query_type, question=smp.item.question, answer=smp.answer,
            ground_truth=smp.item.ground_truth, retrieved_chunks=smp.chunk_ids,
            source_hit=set(smp.item.source_doc_ids) <= set(smp.doc_ids), scores=sc, diagnosis=d,
        ))

    by_type: dict[str, list[MetricScores]] = defaultdict(list)
    for r in results:
        by_type[r.query_type].append(r.scores)
    counts, dominant, rx = summarize_failures([r.diagnosis for r in results])
    summary = EvalSummary(
        mode=mode, sample_count=len(results), averages=_avg(scores),
        nan_counts={m: sum(getattr(s, m) is None for s in scores) for m in METRICS},
        averages_by_query_type={k: _avg(v) for k, v in by_type.items()},
        failure_counts=counts, dominant_failure=dominant, mode_prescriptions=rx,
    )
    resp = EvalRunResponse(summary=summary, thresholds=thresholds(), samples=results,
                           elapsed_sec=round(time.perf_counter() - t0, 1))
    if save:
        resp.saved_to = _save(resp, mode)
    logger.info("[eval] mode=%s 평균=%s 진단=%s (%.1fs)", mode, summary.averages.model_dump(), counts,
                resp.elapsed_sec)
    return resp


def _save(resp: EvalRunResponse, mode: str) -> str:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{mode}.json"
    path.write_text(resp.model_dump_json(indent=2), encoding="utf-8")
    return str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")


def _latest(mode: str) -> EvalRunResponse | None:
    files = sorted(RESULTS_DIR.glob(f"*_{mode}.json")) if RESULTS_DIR.exists() else []
    return EvalRunResponse.model_validate_json(files[-1].read_text(encoding="utf-8")) if files else None


def _delta(a: MetricScores, b: MetricScores) -> dict[str, float]:
    return {m: round(getattr(b, m) - getattr(a, m), 4) for m in METRICS
            if getattr(a, m) is not None and getattr(b, m) is not None}


def run_regression(req: RegressionRequest) -> RegressionResponse:
    t0 = time.perf_counter()
    tol = req.tolerance if req.tolerance is not None else get_settings().regression_tolerance
    base = _latest("vector_only") if req.reuse_latest_runs else None
    impr = _latest("hybrid_rerank") if req.reuse_latest_runs else None
    base = base or run_evaluation("vector_only", req.query_types, req.limit)
    impr = impr or run_evaluation("hybrid_rerank", req.query_types, req.limit)

    delta = _delta(base.summary.averages, impr.summary.averages)
    by_type = {qt: _delta(base.summary.averages_by_query_type[qt], impr.summary.averages_by_query_type[qt])
               for qt in base.summary.averages_by_query_type if qt in impr.summary.averages_by_query_type}
    regressed = [m for m, d in delta.items() if d < -tol]
    passed = len(delta) == len(METRICS) and not regressed and mean(delta.values()) > 0
    logger.info("[regression] delta=%s regressed=%s passed=%s", delta, regressed, passed)
    return RegressionResponse(
        baseline_vector_only=base.summary, improved_hybrid_rerank=impr.summary,
        improvement_delta=delta, improvement_delta_by_query_type=by_type, regressed_metrics=regressed,
        regression_passed=passed,
        criteria=f"4개 지표 모두 산출 + 어떤 지표도 {tol} 초과 하락 없음 + 평균 개선폭 > 0",
        elapsed_sec=round(time.perf_counter() - t0, 1),
    )
