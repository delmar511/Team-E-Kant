"""RAGAS 4대 지표 측정기.

호환성 패치
1) ragas 0.2.x 의 ragas.llms.base 는 `langchain_community.chat_models.vertexai` 를 import 하는데,
   최신 langchain-community 에서는 이 모듈이 제거되어 ImportError 가 난다 -> import 전에 stub 모듈 주입.
2) RAGAS 는 judge 호출 시 temperature=1e-8 을 강제하는데, gpt-5 계열 추론 모델은 기본값(1) 외 temperature 를
   거부한다 -> get_temperature() 를 1.0 으로 고정한 래퍼 사용.
"""
from __future__ import annotations

import math
import os
import sys
import types
from functools import lru_cache

from shared.core.logger import get_logger
from shared.core.vector_store import get_embeddings, get_llm
from shared.exceptions import ExternalServiceException
from src.evaluation.schemas import METRICS, MetricScores

logger = get_logger(__name__)
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")


def patch_ragas_compat() -> list[str]:
    """누락된 vertexai 모듈에 stub 을 넣는다. 반환: 적용한 패치 목록."""
    applied = []
    try:
        import langchain_community.chat_models.vertexai  # noqa: F401
    except Exception:
        stub = types.ModuleType("langchain_community.chat_models.vertexai")

        class ChatVertexAI:  # isinstance 비교에만 쓰이는 자리표시자
            pass

        stub.ChatVertexAI = ChatVertexAI
        sys.modules["langchain_community.chat_models.vertexai"] = stub
        applied.append("langchain_community.chat_models.vertexai.ChatVertexAI")
    try:
        from langchain_community.llms import VertexAI  # noqa: F401
    except Exception:
        import langchain_community.llms as llms_mod

        class VertexAI:  # pragma: no cover
            pass

        llms_mod.VertexAI = VertexAI
        applied.append("langchain_community.llms.VertexAI")
    if applied:
        logger.info("[ragas] 호환성 stub 패치 적용: %s", applied)
    return applied


@lru_cache(maxsize=1)
def _ragas():
    patch_ragas_compat()
    from datasets import Dataset
    from ragas import evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import answer_relevancy, context_precision, context_recall, faithfulness
    from ragas.run_config import RunConfig

    class ReasoningSafeLLMWrapper(LangchainLLMWrapper):
        """추론 모델은 temperature 1 만 허용 -> RAGAS 의 저온도 강제를 무력화."""

        def get_temperature(self, n: int) -> float:
            return 1.0

    return types.SimpleNamespace(
        Dataset=Dataset, evaluate=evaluate, RunConfig=RunConfig,
        LLMWrapper=ReasoningSafeLLMWrapper, EmbWrapper=LangchainEmbeddingsWrapper,
        metrics=[context_precision, context_recall, faithfulness, answer_relevancy],
    )


def _clean(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else round(f, 4)


def run_ragas(questions: list[str], answers: list[str], contexts: list[list[str]],
              ground_truths: list[str]) -> list[MetricScores]:
    r = _ragas()
    dataset = r.Dataset.from_dict({
        "user_input": questions,
        "response": answers,
        "retrieved_contexts": contexts,
        "reference": ground_truths,
    })
    try:
        result = r.evaluate(
            dataset,
            metrics=r.metrics,
            llm=r.LLMWrapper(get_llm()),
            embeddings=r.EmbWrapper(get_embeddings()),
            run_config=r.RunConfig(max_workers=8, timeout=240, max_retries=3),
            raise_exceptions=False,  # 개별 지표 실패는 NaN 으로 남기고 전체 평가는 계속
            show_progress=False,
        )
    except Exception as e:
        raise ExternalServiceException(f"RAGAS 평가 실패: {e}") from e
    df = result.to_pandas()
    out = [MetricScores(**{m: _clean(row.get(m)) for m in METRICS}) for row in df.to_dict("records")]
    nan = {m: sum(getattr(s, m) is None for s in out) for m in METRICS}
    logger.info("[ragas] %d samples 평가 완료, NaN=%s", len(out), nan)
    return out
