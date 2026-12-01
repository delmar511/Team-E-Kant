"""README 캡처용 시연 스크립트: 과제 1~4 의 필수 API 를 순서대로 호출하고 응답을 docs/api/ 에 저장한다.

사용: (서버 실행 중) uv run python scripts/run_demo.py [--base http://localhost:8010] [--skip-eval]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parents[1] / "docs" / "api"

PERSONALIZED = {
    "query": "지금 보던 제니스 G15 라인업에서 RTX 4070에 램 32GB 짜리로 추천해줘. 발열 덜한 거면 좋겠어",
    "activity_log": {
        "user_id": "U-1024",
        "viewed_products": ["ZEN-G15-R7-4060-16G", "ZEN-G15-I7-4070-16G", "AST-G15-R7-4070-32G"],
        "search_keywords": ["게이밍 노트북 발열", "RTX 4070 노트북", "라이젠7 게이밍"],
        "cart_products": ["ZEN-G15-R7-4060-16G"],
        "purchased_products": [],
        "review_notes": ["팬 소음 큰 제품은 싫음", "배그 프레임 안정적인지 중요"],
    },
    "max_price": 3000000,
    "top_k": 3,
}

STEPS = [
    # (저장 이름, 메서드, 경로, 본문, 그룹)
    ("01_validation_422", "POST", "/v1/chatbot/ask", {"question": "", "department": "MARKETING", "top_k": 50}, "task1"),
    ("02_chunks_preview", "POST", "/v1/chatbot/chunks/preview", {"doc_id": "FIN-001", "sample_count": 2}, "task2"),
    ("03_index_first", "POST", "/v1/chatbot/documents/index", {"chunk_strategy": "small"}, "task2"),
    ("04_index_second", "POST", "/v1/chatbot/documents/index", {"chunk_strategy": "small"}, "task2"),
    ("05_ask_finance", "POST", "/v1/chatbot/ask",
     {"question": "해외 출장 가면 일비랑 숙박비는 얼마까지 나오나요?", "department": "FINANCE"}, "task2"),
    ("06_ask_wrong_department", "POST", "/v1/chatbot/ask",
     {"question": "해외 출장 가면 일비랑 숙박비는 얼마까지 나오나요?", "department": "IT"}, "task2"),
    ("07_ask_no_evidence", "POST", "/v1/chatbot/ask", {"question": "회사 주차장 월 정기권 가격은 얼마인가요?"}, "task2"),
    ("08_catalog_sync_first", "POST", "/v1/recommend/catalog/sync", None, "task3"),
    ("09_catalog_sync_second", "POST", "/v1/recommend/catalog/sync", None, "task3"),
    ("10_hybrid_model_code", "POST", "/v1/recommend/search/hybrid", {"query": "ZEN-G15-R7-4070-32G", "top_k": 5}, "task3"),
    ("11_hybrid_base_model", "POST", "/v1/recommend/search/hybrid", {"query": "ZEN-G15 라인업", "top_k": 5}, "task3"),
    ("12_hybrid_prefilter", "POST", "/v1/recommend/search/hybrid",
     {"query": "가벼운 사무용 노트북", "category": "노트북", "max_price": 1000000, "top_k": 5}, "task3"),
    ("13_personalized", "POST", "/v1/recommend/personalized", PERSONALIZED, "task3"),
    ("14_eval_dataset", "GET", "/v1/evaluations/dataset", None, "task4"),
    ("15_eval_run_vector_only", "POST", "/v1/evaluations/run", {"mode": "vector_only"}, "task4"),
    ("16_eval_run_hybrid_rerank", "POST", "/v1/evaluations/run", {"mode": "hybrid_rerank"}, "task4"),
    ("17_eval_regression", "POST", "/v1/evaluations/regression", {"reuse_latest_runs": True}, "task4"),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8010")
    ap.add_argument("--skip-eval", action="store_true")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    with httpx.Client(base_url=args.base, timeout=900) as c:
        for name, method, path, body, group in STEPS:
            if args.skip_eval and group == "task4":
                continue
            t0 = time.perf_counter()
            r = c.request(method, path, json=body)
            data = r.json()
            record = {"request": {"method": method, "path": path, "body": body},
                      "status_code": r.status_code, "response": data}
            (OUT / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[{r.status_code}] {method} {path:<34} -> {name}.json ({time.perf_counter() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
