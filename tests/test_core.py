"""API 키·DB 없이 도는 단위 테스트."""
import pytest
from fastapi.testclient import TestClient

from shared.core.config import Settings
from shared.schemas.response import APIResponse
from src.chatbot.chunker import chunk_id, make_splitter, sha256
from src.chatbot.generator import validate_citations
from src.evaluation.diagnosis import diagnose
from src.evaluation.schemas import MetricScores
from src.recommend.hybrid import build_filter, weighted_rrf
from src.recommend.tokenizer import has_model_code, model_code_tokens, tokenize


# ---------------- 과제 1 ----------------
def test_db_url_conversion():
    s = Settings(database_url="postgres://u:p@h:5432/db")
    assert s.sqlalchemy_url == "postgresql+psycopg://u:p@h:5432/db"
    assert s.psycopg_url == "postgresql://u:p@h:5432/db"
    assert "p@" not in s.masked_db_url()


def test_default_llm_settings():
    s = Settings(_env_file=None, llm_model="gpt-5-mini")
    assert s.llm_reasoning_effort in {"minimal", "low", "medium", "high"}


def test_api_response_generic():
    ok = APIResponse[int].ok(3)
    assert ok.success and ok.data == 3 and ok.code == "SUCCESS"
    fail = APIResponse.fail("X", "msg")
    assert not fail.success and fail.data is None


@pytest.fixture(scope="module")
def client():
    from src.main import app
    return TestClient(app)  # with 블록이 아니므로 lifespan(DB) 은 실행되지 않음


def test_validation_error_is_standard_422(client):
    r = client.post("/v1/chatbot/ask", json={"question": "", "department": "SALES", "top_k": 99})
    assert r.status_code == 422
    body = r.json()
    assert body["success"] is False and body["code"] == "VALIDATION_ERROR"
    fields = {e["field"] for e in body["errors"]}
    assert {"body.question", "body.department", "body.top_k"} <= fields


def test_404_is_standard(client):
    r = client.get("/no/such/path")
    assert r.status_code == 404 and r.json()["success"] is False


# ---------------- 과제 2 ----------------
def test_chunk_id_is_deterministic():
    h = sha256("본문")
    assert chunk_id("HR-001", 3, h) == f"HR-001_3_{h[:8]}"
    assert sha256("본문") == h and sha256("본문 ") != h


def test_small_vs_large_split():
    text = "\n\n".join(f"## 제{i}조 (항목)\n" + "가나다라마바사 " * 30 for i in range(1, 6))
    small = make_splitter(300, 50).split_text(text)
    large = make_splitter(1000, 150).split_text(text)
    assert len(small) > len(large)
    assert all(len(c) <= 300 for c in small)


def test_citation_reverse_mapping():
    # 범위 밖 번호(9)는 버리고, 본문 표기와 보고 목록을 대조
    assert validate_citations("A입니다.[1] B입니다.[3]", [1, 3, 9], 4) == [1, 3]
    assert validate_citations("근거 없음", [], 4) == []
    assert validate_citations("A입니다.[2]", [1], 4) == [2]  # 본문 표기 우선


# ---------------- 과제 3 ----------------
def test_model_code_tokens_cover_partial_and_full():
    t = model_code_tokens("ZEN-G15-R7-4070-32G")
    assert "zen-g15-r7-4070-32g" in t and "zeng15r7407032g" in t
    assert "zen-g15" in t and "zen-g15-r7" in t and "4070" in t


def test_tokenize_mixed_korean_and_code():
    toks = tokenize("ZEN-G15-R7-4070-32G 게이밍 노트북 추천")
    assert "zen-g15-r7-4070-32g" in toks and "게이밍" in toks and "노트북" in toks
    assert has_model_code("ZEN-G15 보여줘") and not has_model_code("가벼운 노트북")


def test_weighted_rrf_formula():
    fused = weighted_rrf({"bm25": ["a", "b"], "vector": ["b", "c"]}, {"bm25": 0.7, "vector": 0.3}, k=60)
    score = {h.key: h.score for h in fused}
    assert score["a"] == pytest.approx(0.7 / 61)
    assert score["b"] == pytest.approx(0.7 / 62 + 0.3 / 61)
    assert score["c"] == pytest.approx(0.3 / 62)
    assert fused[0].key == "b"


def test_jsonb_prefilter():
    assert build_filter(None, None) is None
    assert build_filter("노트북", None) == {"category": {"$eq": "노트북"}}
    assert build_filter("노트북", 1_000_000) == {"$and": [{"category": {"$eq": "노트북"}},
                                                         {"price": {"$lte": 1_000_000}}]}


# ---------------- 과제 4 ----------------
def test_diagnosis_branches():
    d = diagnose(MetricScores(context_precision=0.2, context_recall=0.3, faithfulness=0.9, answer_relevancy=0.8))
    assert d.primary_failure == "RETRIEVAL_FAILURE" and "RANKING_FAILURE" not in d.failure_types
    d = diagnose(MetricScores(context_precision=0.3, context_recall=1.0, faithfulness=0.9, answer_relevancy=0.8))
    assert d.primary_failure == "RANKING_FAILURE" and "Re-ranking" in d.prescriptions[0]
    d = diagnose(MetricScores(context_precision=1.0, context_recall=1.0, faithfulness=0.2, answer_relevancy=0.8))
    assert d.primary_failure == "HALLUCINATION"
    d = diagnose(MetricScores(context_precision=1.0, context_recall=1.0, faithfulness=1.0, answer_relevancy=0.9))
    assert d.primary_failure == "PASS"
    d = diagnose(MetricScores(context_precision=1.0, context_recall=None, faithfulness=1.0, answer_relevancy=0.9))
    assert "METRIC_MISSING" in d.failure_types


def test_ragas_vertexai_stub_patch():
    from src.evaluation.ragas_runner import patch_ragas_compat
    patch_ragas_compat()
    import ragas.llms  # noqa: F401  - 패치 없이는 ModuleNotFoundError
