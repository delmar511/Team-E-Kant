"""lifespan 에서 호출: 필수 샘플 파일이 없으면 생성한다 (있으면 그대로 둔다)."""
from __future__ import annotations

import json
from pathlib import Path

from shared.core.config import get_settings
from shared.core.logger import get_logger
from src.bootstrap.golden_qa import GOLDEN_QA
from src.bootstrap.policy_docs import POLICY_DOCS
from src.bootstrap.product_catalog import generate_products

logger = get_logger(__name__)


def render_policy_markdown(doc: dict) -> str:
    header = "\n".join(
        f"{k}: {doc[k]}" for k in ("doc_id", "title", "department", "version", "effective_date")
    )
    return f"---\n{header}\n---\n{doc['body'].strip()}\n"


def ensure_sample_data() -> dict[str, str]:
    """반환: 파일별 상태 (created / exists)."""
    s = get_settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.policy_dir.mkdir(parents=True, exist_ok=True)
    status: dict[str, str] = {}

    for doc in POLICY_DOCS:
        path = s.policy_dir / f"{doc['doc_id']}.md"
        status[path.relative_to(s.data_dir).as_posix()] = _write_if_missing(path, lambda d=doc: render_policy_markdown(d))

    status["korean_products.json"] = _write_if_missing(
        s.products_path, lambda: json.dumps(generate_products(), ensure_ascii=False, indent=1)
    )
    status["golden_qa.json"] = _write_if_missing(
        s.golden_qa_path, lambda: json.dumps(GOLDEN_QA, ensure_ascii=False, indent=2)
    )
    created = [k for k, v in status.items() if v == "created"]
    logger.info("샘플 데이터 점검 완료: 총 %d개 파일, 신규 생성 %d개 %s", len(status), len(created), created or "")
    return status


def _write_if_missing(path: Path, render) -> str:
    if path.exists() and path.stat().st_size > 0:
        return "exists"
    path.write_text(render(), encoding="utf-8")
    return "created"
