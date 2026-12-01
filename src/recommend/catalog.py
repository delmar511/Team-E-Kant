"""카탈로그 로드와 100건 배치 증분 적재."""
from __future__ import annotations

import json
import time
from functools import lru_cache

from langchain_core.documents import Document
from pydantic import ValidationError

from shared.core.config import get_settings
from shared.core.logger import get_logger
from shared.core.vector_store import fetch_collection_rows, get_vector_store
from shared.exceptions import DataSourceException, ExternalServiceException
from src.recommend.schemas import CatalogSyncResponse, KoreanProductMetadata, RawProduct

logger = get_logger(__name__)
_META_FIELDS = set(KoreanProductMetadata.model_fields)


def _read_raw() -> list[dict]:
    path = get_settings().products_path
    if not path.exists():
        raise DataSourceException(f"카탈로그 파일이 없습니다: {path}")
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise DataSourceException(f"카탈로그 JSON 형식 오류: {e}") from e
    if not isinstance(rows, list):
        raise DataSourceException("카탈로그 최상위는 배열이어야 합니다.")
    return rows


def parse_products(rows: list[dict]) -> tuple[list[RawProduct], int, int]:
    """반환: (유효·중복제거 상품, 검증 실패 수, 파일 내 중복 수)."""
    seen: set[str] = set()
    out, invalid, dup = [], 0, 0
    for row in rows:
        try:
            p = RawProduct.model_validate(row)
        except ValidationError as e:
            invalid += 1
            logger.warning("[catalog] 검증 실패 행 건너뜀: %s (%d errors)", row.get("product_id"), e.error_count())
            continue
        if p.product_id in seen:
            dup += 1
            continue
        seen.add(p.product_id)
        out.append(p)
    return out, invalid, dup


@lru_cache(maxsize=1)
def load_products() -> tuple[RawProduct, ...]:
    """BM25 색인·후보 조회용 상품 목록 (프로세스 캐시)."""
    products, _, _ = parse_products(_read_raw())
    return tuple(products)


def product_lookup() -> dict[str, RawProduct]:
    """product_id / model_code(대소문자 무시) -> 상품."""
    idx: dict[str, RawProduct] = {}
    for p in load_products():
        idx[p.product_id.upper()] = p
        idx[p.model_code.upper()] = p
    return idx


def to_document(p: RawProduct) -> Document:
    reviews = " / ".join(p.reviews)
    content = (
        f"{p.name}\n모델코드: {p.model_code} (베이스 모델 {p.base_model})\n"
        f"카테고리: {p.category} | 가격: {p.price:,}원 | 평점 {p.rating} ({p.review_count}건)\n"
        f"사양: {p.cpu}, {p.gpu}, RAM {p.ram_gb}GB, SSD {p.storage_gb}GB"
        + (f", {p.display_inch}형" if p.display_inch else "") + f", {p.weight_kg}kg\n"
        f"{p.description}\n고객 리뷰: {reviews}"
    )
    return Document(page_content=content, metadata=p.model_dump(include=_META_FIELDS))


def sync_catalog() -> CatalogSyncResponse:
    t0 = time.perf_counter()
    s = get_settings()
    rows = _read_raw()
    products, invalid, dup = parse_products(rows)

    existing = {r["id"] for r in fetch_collection_rows(s.product_collection, ("id",))}
    todo = [p for p in products if p.product_id not in existing]
    skipped = len(products) - len(todo)
    logger.info("[catalog/sync] 파일 %d건, 유효 %d건, 기존 적재 %d건 스킵, 신규 %d건",
                len(rows), len(products), skipped, len(todo))

    store = get_vector_store(s.product_collection)
    bs = s.catalog_batch_size
    batches = (len(todo) + bs - 1) // bs
    inserted = 0
    for b in range(batches):
        chunk = todo[b * bs:(b + 1) * bs]
        try:
            store.add_documents([to_document(p) for p in chunk], ids=[p.product_id for p in chunk])
        except Exception as e:
            raise ExternalServiceException(
                f"배치 {b + 1}/{batches} 적재 실패 (앞선 {inserted}건은 저장됨, 재호출 시 이어서 적재): {e}"
            ) from e
        inserted += len(chunk)
        logger.info("[catalog/sync] batch %d/%d: %d건 적재 (누적 %d/%d)", b + 1, batches, len(chunk),
                    inserted, len(todo))

    if inserted == 0:
        logger.info("[catalog/sync] 신규 상품 없음 - %d건 전부 스킵", skipped)
    load_products.cache_clear()
    return CatalogSyncResponse(
        total_in_file=len(rows), valid_products=len(products), invalid_rows=invalid, duplicate_in_file=dup,
        skipped_existing=skipped, inserted=inserted, batch_size=bs, batches=batches,
        elapsed_sec=round(time.perf_counter() - t0, 2),
    )
