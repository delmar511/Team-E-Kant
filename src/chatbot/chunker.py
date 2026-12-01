"""사내 규정 문서 로드와 계층적 구분자 기반 청킹."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from shared.core.config import get_settings
from shared.exceptions import DataSourceException, NotFoundException
from src.chatbot.schemas import ChunkStrategy, PolicyMetadata

# 조항(##) -> 문단 -> 줄(목록 항목) -> 문장 -> 어절 -> 글자 순으로 자른다
SEPARATORS = ["\n## ", "\n\n", "\n- ", "\n", ". ", " ", ""]
_HEADING = re.compile(r"^#{1,3} (.+)$", re.M)


@dataclass
class PolicyDocument:
    doc_id: str
    title: str
    department: str
    version: str
    effective_date: str
    source: str
    body: str


def load_policy_documents(doc_ids: list[str] | None = None) -> list[PolicyDocument]:
    s = get_settings()
    files = sorted(s.policy_dir.glob("*.md"))
    if not files:
        raise DataSourceException(f"규정 문서가 없습니다: {s.policy_dir}")
    docs = [_parse(p) for p in files]
    if doc_ids:
        wanted = set(doc_ids)
        missing = wanted - {d.doc_id for d in docs}
        if missing:
            raise NotFoundException(f"존재하지 않는 문서 ID: {sorted(missing)}")
        docs = [d for d in docs if d.doc_id in wanted]
    return docs


def _parse(path: Path) -> PolicyDocument:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise DataSourceException(f"메타데이터 헤더가 없습니다: {path.name}")
    _, header, body = text.split("---", 2)
    meta = dict(line.split(": ", 1) for line in header.strip().splitlines())
    return PolicyDocument(source=path.name, body=body.strip(), **meta)


def make_splitter(chunk_size: int, chunk_overlap: int) -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=SEPARATORS,
        keep_separator="start",
        strip_whitespace=True,
    )


def strategy_params(strategy: ChunkStrategy) -> tuple[int, int]:
    s = get_settings()
    if strategy == "small":
        return s.small_chunk_size, s.small_chunk_overlap
    return s.large_chunk_size, s.large_chunk_overlap


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def split_document(doc: PolicyDocument, splitter: RecursiveCharacterTextSplitter,
                   strategy: ChunkStrategy) -> list[Document]:
    """문서를 청크로 나누고 PolicyMetadata 를 붙인다. 청크 앞에 문서 제목·조항명을 붙여 문맥을 보존한다."""
    out: list[Document] = []
    for i, piece in enumerate(splitter.split_text(doc.body)):
        section = _section_of(doc.body, piece)
        content = f"[{doc.title} | {section}]\n{piece}"
        meta = PolicyMetadata(
            doc_id=doc.doc_id, title=doc.title, department=doc.department, version=doc.version,
            effective_date=doc.effective_date, source=doc.source, section=section,
            chunk_index=i, chunk_strategy=strategy, content_hash=sha256(content),
        )
        out.append(Document(page_content=content, metadata=meta.model_dump()))
    return out


def _section_of(body: str, piece: str) -> str:
    """청크가 시작하는 위치 직전의 가장 가까운 조항 제목을 찾는다."""
    own = _HEADING.search(piece)
    if own and piece.lstrip().startswith("#"):
        return own.group(1).strip()
    pos = body.find(piece[:40])
    headings = [m for m in _HEADING.finditer(body) if pos < 0 or m.start() <= pos]
    return headings[-1].group(1).strip() if headings else "본문"


def chunk_id(doc_id: str, chunk_index: int, content_hash: str) -> str:
    """중복 적재 방지용 결정적 커스텀 ID."""
    return f"{doc_id}_{chunk_index}_{content_hash[:8]}"
