"""docs/api/*.json(실제 API 응답)과 docs/logs/server.log(실제 서버 로그)를 터미널 스타일로 렌더링해
headless Chrome 으로 docs/images/*.png 캡처를 만든다.

사용: uv run python scripts/make_screenshots.py [--chrome "C:/Program Files/Google/Chrome/Application/chrome.exe"]
"""
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API, LOG, OUT = ROOT / "docs" / "api", ROOT / "docs" / "logs" / "server.log", ROOT / "docs" / "images"
WIDTH = 1280
LINE_PX = 19

CSS = """
body{margin:0;background:#0f172a;font-family:Consolas,'D2Coding','Malgun Gothic',monospace;color:#e2e8f0}
.win{margin:16px;border-radius:10px;overflow:hidden;border:1px solid #334155;background:#111827}
.bar{background:#1f2937;padding:9px 14px;font:600 14px 'Segoe UI','Malgun Gothic',sans-serif;color:#cbd5e1;display:flex;gap:8px;align-items:center}
.dot{width:12px;height:12px;border-radius:50%;display:inline-block}
.req{padding:10px 16px;border-bottom:1px solid #334155;font-size:13.5px;color:#93c5fd;white-space:pre-wrap}
.st{display:inline-block;padding:1px 8px;border-radius:4px;font-weight:700;margin-right:8px}
.ok{background:#166534;color:#dcfce7}.err{background:#9a3412;color:#ffedd5}
pre{margin:0;padding:12px 16px;font-size:13.5px;line-height:19px;white-space:pre-wrap;word-break:break-all}
mark{background:#facc15;color:#111;border-radius:3px;padding:0 2px}
.hl{display:inline-block;width:100%;background:rgba(250,204,21,.25);box-shadow:-16px 0 0 rgba(250,204,21,.25),inset 3px 0 0 #facc15}
.k{color:#7dd3fc}.s{color:#86efac}.n{color:#fda4af}.b{color:#c4b5fd}
.note{padding:6px 16px 12px;color:#94a3b8;font:12px 'Segoe UI','Malgun Gothic',sans-serif}
"""


def colorize(js: str) -> str:
    js = html.escape(js)
    js = re.sub(r'(&quot;[^&]*?(?:&[^q][^;]*;[^&]*?)*&quot;)(\s*:)', r'<span class="k">\1</span>\2', js)
    js = re.sub(r':\s(&quot;.*?&quot;)(,?)$', r': <span class="s">\1</span>\2', js, flags=re.M)
    js = re.sub(r':\s(-?\d+(?:\.\d+)?)(,?)$', r': <span class="n">\1</span>\2', js, flags=re.M)
    js = re.sub(r':\s(true|false|null)(,?)$', r': <span class="b">\1</span>\2', js, flags=re.M)
    return js


def mark(text: str, highlights: list[str]) -> str:
    for h in highlights:
        text = text.replace(html.escape(h), f"<mark>{html.escape(h)}</mark>")
    return text


def mark_lines(raw: str, colored: str, highlights: list[str]) -> str:
    """원문 줄에 강조 문자열이 있으면 (색칠된) 해당 줄 전체를 강조한다."""
    out = []
    for r, c in zip(raw.split("\n"), colored.split("\n")):
        out.append(f'<span class="hl">{c}</span>' if any(h in r for h in highlights) else c)
    return "\n".join(out)


def page(title: str, body_html: str, req: str = "", status: int | None = None, note: str = "") -> str:
    st = ""
    if status is not None:
        st = f'<span class="st {"ok" if status < 400 else "err"}">HTTP {status}</span>'
    req_html = f'<div class="req">{st}{html.escape(req)}</div>' if req or st else ""
    dots = "".join(f'<span class="dot" style="background:{c}"></span>' for c in ("#ef4444", "#f59e0b", "#22c55e"))
    note_html = f'<div class="note">{html.escape(note)}</div>' if note else ""
    return (f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>"
            f"<div class='win'><div class='bar'>{dots}&nbsp;{html.escape(title)}</div>{req_html}"
            f"<pre>{body_html}</pre>{note_html}</div></body></html>")


def load(name: str) -> dict:
    return json.loads((API / f"{name}.json").read_text(encoding="utf-8"))


def api_shot(name: str, title: str, highlights: list[str], trim=None, note: str = "") -> tuple[str, int]:
    rec = load(name)
    resp = trim(rec["response"]) if trim else rec["response"]
    text = json.dumps(resp, ensure_ascii=False, indent=2)
    req = f'{rec["request"]["method"]} {rec["request"]["path"]}'
    if rec["request"]["body"] is not None:
        req += "\n" + json.dumps(rec["request"]["body"], ensure_ascii=False)
    body = mark_lines(text, colorize(text), highlights)
    lines = text.count("\n") + 1 + sum(len(l) // 140 for l in text.splitlines())
    return page(title, body, req, rec["status_code"], note), lines + req.count("\n") + 5


def log_shot(title: str, pattern: str, highlights: list[str], start: str | None = None, end: str | None = None,
             max_line=230) -> tuple[str, int]:
    lines = LOG.read_text(encoding="utf-8").splitlines()
    if start:
        i = next(k for k, l in enumerate(lines) if start in l)
        j = next(k for k, l in enumerate(lines) if k > i and end in l)
        sel = lines[i:j + 1]
    else:
        sel = [l for l in lines if re.search(pattern, l)]
    sel = [l if len(l) <= max_line else l[:max_line] + " …" for l in sel]
    text = "\n".join(sel)
    body = mark(html.escape(text), highlights)
    n = len(sel) + sum(len(l) // 140 for l in sel)
    return page(title, body), n + 3


def drop(d: dict, path: list[str], keep=None):
    cur = d
    for p in path[:-1]:
        cur = cur[p]
    if keep is None:
        cur.pop(path[-1], None)
    else:
        cur[path[-1]] = keep(cur[path[-1]])
    return d


def build() -> list[tuple[str, str, int]]:
    shots = []
    h, n = log_shot("uvicorn src.main:app --port 8010  —  lifespan 초기화 로그", "",
                    ["lifespan 초기화 완료", "신규 생성 14개", "컬렉션 준비 완료", "Application startup complete."],
                    start="Started server process", end="Uvicorn running")
    shots.append(("01_lifespan", h, n))
    h, n = api_shot("01_validation_422", "입력값 검증 실패 → APIResponse.fail (422)",
                    ['"VALIDATION_ERROR"', '"body.question"', '"body.department"', '"body.top_k"'])
    shots.append(("02_validation_422", h, n))

    def preview_trim(r):
        for k in ("small", "large"):
            r["data"][k]["samples"] = r["data"][k]["samples"][:1]
            s = r["data"][k]["samples"][0]
            s["content"] = s["content"][:160] + " …"
        return r
    h, n = api_shot("02_chunks_preview", "/v1/chatbot/chunks/preview — small vs large", ['"total_chunks": 7', '"total_chunks": 2'],
                    preview_trim, "samples 는 전략별 첫 번째 청크만 표시 (전체: docs/api/02_chunks_preview.json)")
    shots.append(("03_chunks_preview", h, n))

    def idx_trim(r):
        r["data"]["documents"] = r["data"]["documents"][:3]
        return r
    h, n = api_shot("03_index_first", "/v1/chatbot/documents/index — 1차 호출", ['"indexed_chunks": 61'], idx_trim,
                    "documents 는 12개 중 3개만 표시")
    shots.append(("04_index_first", h, n))
    h, n = api_shot("04_index_second", "/v1/chatbot/documents/index — 2차 호출 (해시 일치 → 전부 스킵)",
                    ['"skipped_chunks": 61', '"indexed_chunks": 0,', '"embedding_calls_saved": 61'], idx_trim,
                    "documents 는 12개 중 3개만 표시")
    shots.append(("05_index_second", h, n))
    h, n = api_shot("05_ask_finance", "/v1/chatbot/ask — 부서 필터 + 실제 인용 출처만 반환",
                    ['"retrieved_count": 4', '"cited_numbers"', '"citation_number": 1', '"citation_number": 3'])
    shots.append(("06_ask", h, n))
    h, n = api_shot("07_ask_no_evidence", "/v1/chatbot/ask — 근거 없는 질문 (환각 방어)",
                    ['"sources": []', '"cited_numbers": []'])
    shots.append(("07_ask_no_evidence", h, n))

    h, n = log_shot("서버 로그 — /v1/recommend/catalog/sync 1차(1,000건 적재) · 2차(1,000건 스킵)", r"catalog/sync",
                    ["신규 1000건", "batch 10/10", "기존 적재 1000건 스킵", "1000건 전부 스킵"])
    shots.append(("08_catalog_sync_log", h, n))
    rec1, rec2 = load("08_catalog_sync_first"), load("09_catalog_sync_second")
    text = ("# 1차 호출\n" + json.dumps(rec1["response"]["data"], ensure_ascii=False, indent=2) +
            "\n\n# 2차 호출\n" + json.dumps(rec2["response"]["data"], ensure_ascii=False, indent=2))
    shots.append(("09_catalog_sync_response", page("POST /v1/recommend/catalog/sync — 응답 data (1차 / 2차)",
                                                   mark_lines(text, colorize(text),['"inserted": 1000', '"skipped_existing": 1000'])),
                  text.count("\n") + 4))

    def hyb_trim(r):
        r["data"]["results"] = r["data"]["results"][:5]
        r["data"]["query_tokens"] = r["data"]["query_tokens"]
        return r
    h, n = api_shot("10_hybrid_model_code", "/v1/recommend/search/hybrid — 모델코드 질의 1위",
                    ['"rank": 1,', '"model_code": "ZEN-G15-R7-4070-32G"', '"model_code_detected": true'], hyb_trim)
    shots.append(("10_hybrid_rank1", h, n))
    h, n = api_shot("12_hybrid_prefilter", "/v1/recommend/search/hybrid — 카테고리 $eq · 예산 $lte Pre-filter",
                    ['"$eq": "노트북"', '"$lte": 1000000'])
    shots.append(("11_hybrid_prefilter", h, n))
    h, n = api_shot("13_personalized", "/v1/recommend/personalized — 이원화 질의 변환 + 2단계 Re-ranking",
                    ['"keyword_query"', '"semantic_query"', '"stage1_order"', '"one_line_spec"', '"reason"'])
    shots.append(("12_personalized", h, n))

    def ds_trim(r):
        r["data"]["items"] = r["data"]["items"][:2] + [f"... 총 {r['data']['total']}문항"]
        return r
    h, n = api_shot("14_eval_dataset", "/v1/evaluations/dataset — Golden QA", ['"total": 22', '"by_query_type"'], ds_trim)
    shots.append(("13_eval_dataset", h, n))

    def run_trim(r):
        samples = r["data"]["samples"]
        fail = [s for s in samples if s["diagnosis"]["primary_failure"] == "RETRIEVAL_FAILURE"]
        r["data"]["samples"] = fail[:1] + [f"... 총 {len(samples)}문항 중 RETRIEVAL_FAILURE {len(fail)}건: "
                                           + ", ".join(s["qa_id"] for s in fail)]
        r["data"]["summary"].pop("averages_by_query_type", None)
        return r
    h, n = api_shot("15_eval_run_vector_only", "/v1/evaluations/run — vector_only (Baseline) 진단",
                    ['"RETRIEVAL_FAILURE"', '"RETRIEVAL_FAILURE": 3', '"source_hit": false'], run_trim,
                    "samples 는 RETRIEVAL_FAILURE 첫 문항만 표시 (전체: docs/api/15_eval_run_vector_only.json)")
    shots.append(("14_eval_run_vector_only", h, n))

    def reg_trim(r):
        for k in ("baseline_vector_only", "improved_hybrid_rerank"):
            r["data"][k] = {kk: r["data"][k][kk] for kk in ("mode", "sample_count", "averages", "failure_counts")}
        return r
    h, n = api_shot("17_eval_regression", "/v1/evaluations/regression — 회귀 검증",
                    ['"improvement_delta"', '"regression_passed": true', '"regressed_metrics": []'], reg_trim)
    shots.append(("15_regression", h, n))
    return shots


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", default=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for name, doc, lines in build():
            src = Path(tmp) / f"{name}.html"
            src.write_text(doc, encoding="utf-8")
            height = min(140 + lines * LINE_PX, 4000)
            out = OUT / f"{name}.png"
            subprocess.run([args.chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                            f"--window-size={WIDTH},{height}", f"--screenshot={out}", src.as_uri()],
                           check=True, capture_output=True, timeout=60)
            print(f"{out.relative_to(ROOT)}  ({WIDTH}x{height})")


if __name__ == "__main__":
    main()
