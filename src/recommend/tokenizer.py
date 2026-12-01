"""BM25 용 토크나이저: 복합 모델코드(하이픈) 역색인 + 한국어 형태소.

모델코드 'ZEN-G15-R7-4070-32G' 는 다음 토큰을 모두 만든다.
- 전체 일련번호      : zen-g15-r7-4070-32g 및 붙여쓰기형 zeng15r7407032g
- 단계별 접두(부분)  : zen-g15 (베이스 모델), zen-g15-r7, zen-g15-r7-4070
- 개별 구성요소      : zen, g15, r7, 4070, 32g
따라서 베이스 모델명 질의는 라인업 전체와, 전체 코드 질의는 해당 파생 모델 하나와 가장 강하게 매칭된다.
"""
from __future__ import annotations

import re
from functools import lru_cache

MODEL_CODE_RE = re.compile(r"\b[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+\b")
_ALNUM_RE = re.compile(r"[A-Za-z]+[0-9]*|[0-9]+[A-Za-z]*")
_KEEP_TAGS = {"NNG", "NNP", "XR", "SL", "SN", "SH"}


@lru_cache(maxsize=1)
def _kiwi():
    from kiwipiepy import Kiwi
    return Kiwi()


def model_code_tokens(code: str) -> list[str]:
    parts = [p for p in code.lower().split("-") if p]
    if len(parts) < 2:
        return parts
    full = "-".join(parts)
    tokens = [full, "".join(parts)]
    tokens += ["-".join(parts[:i]) for i in range(2, len(parts))]  # 접두(부분 일련번호)
    tokens += parts
    return tokens


def has_model_code(text: str) -> bool:
    """영문+숫자가 섞인 하이픈 코드가 있으면 모델코드 질의로 본다."""
    return any(re.search(r"[A-Za-z]", m) and re.search(r"\d", m) for m in MODEL_CODE_RE.findall(text))


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    for m in MODEL_CODE_RE.findall(text):
        tokens += model_code_tokens(m)
    rest = MODEL_CODE_RE.sub(" ", text)
    for t in _kiwi().tokenize(rest):
        if t.tag in _KEEP_TAGS:
            tokens.append(t.form.lower())
    # 'RTX4070', '32GB' 같은 붙여쓴 영숫자 토큰도 보존
    tokens += [w.lower() for w in _ALNUM_RE.findall(rest) if len(w) > 1]
    return tokens
