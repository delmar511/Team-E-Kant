"""지표 조합 기반 실패 원인 진단과 엔지니어링 처방전."""
from __future__ import annotations

from collections import Counter

from shared.core.config import get_settings
from src.evaluation.schemas import Diagnosis, FailureType, MetricScores

PRESCRIPTIONS: dict[str, str] = {
    "RETRIEVAL_FAILURE": (
        "[Low Recall] 1차 검색에서 정답 근거가 누락됨 -> BM25 가중치 상향(규정 코드·고유명사 질의), "
        "부서·문서 메타데이터 Pre-filtering 적용, 1차 후보 수(First-stage K) 확대."
    ),
    "RETRIEVAL_FAILURE+HALLUCINATION": (
        "[Low Recall + Low Faithfulness] 근거 없이 답을 지어냄 -> 검색 보강과 함께 "
        "'문맥 밖 추측 금지·근거 없으면 고정 문구' 규칙과 score_threshold 상향."
    ),
    "RANKING_FAILURE": (
        "[Low Precision] 근거는 찾았지만 하위 순위로 밀림/노이즈 문맥 과다 -> 2단계 Re-ranking(LLM·Cross-Encoder) 도입, "
        "최종 Top-K 축소."
    ),
    "HALLUCINATION": (
        "[Low Faithfulness] 문맥에 없는 내용 생성 -> 시스템 프롬프트에 근거 외 생성 금지 명시, "
        "CitedAnswerOutput 스키마로 문장별 인용 강제, 인용 번호 역검증."
    ),
    "ANSWER_RELEVANCY_FAILURE": (
        "[Low Answer Relevancy] 질문 의도와 답변 불일치(동문서답·과잉 답변·근거 없음 응답) -> Query Rewrite, "
        "질문 항목별로 답하도록 답변 형식 지시."
    ),
    "METRIC_MISSING": "[NaN] 일부 지표 산출 실패 -> judge 타임아웃/파싱 오류 확인 후 재평가 (raise_exceptions=False 로 계속 진행됨).",
}
_PRIORITY: list[FailureType] = [
    "RETRIEVAL_FAILURE", "RANKING_FAILURE", "HALLUCINATION", "ANSWER_RELEVANCY_FAILURE", "METRIC_MISSING",
]


def thresholds() -> dict[str, float]:
    s = get_settings()
    return {
        "context_precision": s.eval_threshold_context_precision,
        "context_recall": s.eval_threshold_context_recall,
        "faithfulness": s.eval_threshold_faithfulness,
        "answer_relevancy": s.eval_threshold_answer_relevancy,
    }


def _low(v: float | None, t: float) -> bool:
    return v is not None and v < t


def diagnose(sc: MetricScores) -> Diagnosis:
    t = thresholds()
    types: list[FailureType] = []
    low_recall = _low(sc.context_recall, t["context_recall"])
    low_prec = _low(sc.context_precision, t["context_precision"])
    low_faith = _low(sc.faithfulness, t["faithfulness"])
    low_rel = _low(sc.answer_relevancy, t["answer_relevancy"])

    if low_recall:
        types.append("RETRIEVAL_FAILURE")
    elif low_prec:  # 근거는 찾았는데 정밀도만 낮으면 순위 문제
        types.append("RANKING_FAILURE")
    if low_faith:
        types.append("HALLUCINATION")
    if low_rel:
        types.append("ANSWER_RELEVANCY_FAILURE")
    if any(v is None for v in sc.model_dump().values()):
        types.append("METRIC_MISSING")

    if not types:
        return Diagnosis(primary_failure="PASS", failure_types=["PASS"], prescriptions=[])

    rx = []
    if low_recall and low_faith:
        rx.append(PRESCRIPTIONS["RETRIEVAL_FAILURE+HALLUCINATION"])
    rx += [PRESCRIPTIONS[x] for x in types if not (low_recall and low_faith and x == "HALLUCINATION")]
    primary = next(x for x in _PRIORITY if x in types)
    return Diagnosis(primary_failure=primary, failure_types=types, prescriptions=rx)


def summarize_failures(diags: list[Diagnosis]) -> tuple[dict[str, int], FailureType, list[str]]:
    counts = Counter(x for d in diags for x in d.failure_types)
    failures = {k: v for k, v in counts.items() if k != "PASS"}
    if not failures:
        return dict(counts), "PASS", []
    dominant = max(_PRIORITY, key=lambda x: (failures.get(x, 0), -_PRIORITY.index(x)))
    rx = [PRESCRIPTIONS[x] for x in _PRIORITY if failures.get(x)]
    return dict(counts), dominant, rx
