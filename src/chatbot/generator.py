"""with_structured_output(CitedAnswerOutput) 기반 출처 표기 답변 생성 + 인용 번호 역매핑."""
from __future__ import annotations

import re

from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate

from shared.core.logger import get_logger
from shared.core.vector_store import get_llm
from shared.exceptions import ExternalServiceException
from src.chatbot.schemas import CitedAnswerOutput

logger = get_logger(__name__)

NO_EVIDENCE_ANSWER = "제공된 사내 규정에서 질문에 대한 근거를 찾을 수 없습니다. 정확한 내용은 담당 부서에 문의해 주세요."

SYSTEM_PROMPT = """당신은 한빛테크 사내 규정 안내 챗봇입니다. 반드시 아래 규칙을 지키세요.
1. 오직 [문맥]에 적힌 내용만 근거로 답합니다. 문맥에 없는 수치·절차·예외를 추측하거나 일반 상식으로 보충하지 않습니다.
2. 답변의 각 문장 끝에 그 문장의 근거가 된 문맥 번호를 [1], [2]처럼 표기합니다.
3. cited_numbers 에는 답변에서 실제로 사용한 문맥 번호만 넣습니다. 읽기만 하고 쓰지 않은 번호는 넣지 않습니다.
4. 문맥에 질문에 대한 근거가 없으면 answer 에 정확히 다음 문장만 쓰고 cited_numbers 는 빈 리스트로 둡니다:
"{no_evidence}"
5. 금액·기한·코드는 문맥의 표기를 그대로 옮깁니다."""

HUMAN_PROMPT = "[문맥]\n{context}\n\n[질문]\n{question}"

_prompt = ChatPromptTemplate.from_messages([("system", SYSTEM_PROMPT), ("human", HUMAN_PROMPT)])
_MARK = re.compile(r"\[(\d+)\]")


def format_context(docs: list[Document]) -> str:
    return "\n\n".join(f"[{i}] {d.page_content}" for i, d in enumerate(docs, start=1))


def generate_cited_answer(question: str, docs: list[Document]) -> tuple[str, list[int]]:
    """반환: (답변, 실제 인용된 1-based 문맥 번호). 근거 없으면 (고정 문구, [])."""
    if not docs:
        return NO_EVIDENCE_ANSWER, []

    chain = _prompt | get_llm().with_structured_output(CitedAnswerOutput)
    try:
        out: CitedAnswerOutput = chain.invoke(
            {"context": format_context(docs), "question": question, "no_evidence": NO_EVIDENCE_ANSWER}
        )
    except Exception as e:
        raise ExternalServiceException(f"LLM 답변 생성 실패: {e}") from e

    cited = validate_citations(out.answer, out.cited_numbers, len(docs))
    if not cited or out.answer.strip() == NO_EVIDENCE_ANSWER:
        logger.info("[generate] 근거 없음 -> 고정 문구 반환 (LLM cited=%s)", out.cited_numbers)
        return NO_EVIDENCE_ANSWER, []
    logger.info("[generate] cited=%s (LLM 보고=%s, 검색=%d건)", cited, out.cited_numbers, len(docs))
    return out.answer.strip(), cited


def validate_citations(answer: str, reported: list[int], n_docs: int) -> list[int]:
    """LLM 이 보고한 번호 중 (1) 실제 문맥 범위 안이고 (2) 본문에 [n] 으로 표기된 것만 남긴다.

    본문 표기가 하나도 없으면 범위 검사만 통과한 보고 번호를 쓴다.
    """
    in_range = {n for n in reported if 1 <= n <= n_docs}
    marked = {int(m) for m in _MARK.findall(answer) if 1 <= int(m) <= n_docs}
    cited = (in_range & marked) if marked else in_range
    if marked - in_range:  # 본문에 표기했는데 목록에서 빠뜨린 번호도 출처로 인정
        cited |= marked
    return sorted(cited)
