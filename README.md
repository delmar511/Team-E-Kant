# Enterprise RAG Platform

FastAPI · LangChain · PGVector 기반 엔터프라이즈 RAG 실습 과제 4종을 하나의 서버로 구현했습니다.

| 과제 | 내용 | 엔드포인트 |
|---|---|---|
| 1. 공통 인프라 | 추상 인터페이스 팩토리, `APIResponse[T]`, 3단계 전역 예외 처리, lifespan | `/health` |
| 2. 사내 규정 챗봇 | 청킹 비교, SHA-256 증분 적재, 부서 Pre-filter, 인용 출처 역매핑 | `/v1/chatbot/*` |
| 3. 하이브리드 상품 추천 | 1,000건 배치 증분 적재, 모델코드 BM25 + PGVector 가중치 RRF, Query Rewrite·2단계 Re-ranking | `/v1/recommend/*` |
| 4. RAGAS 평가 | Golden QA, 4대 지표, 실패 원인 진단·처방, 회귀 검증 | `/v1/evaluations/*` |

> 이 README 의 로그·응답은 모두 `scripts/run_demo.py` 실행 결과를 그대로 옮긴 것입니다.
> 원본: [docs/logs/server.log](docs/logs/server.log), [docs/api/](docs/api/) (요청 본문 + 상태 코드 + 응답 JSON).

---

## 실행 방법

```bash
# 0) 사전 준비: Docker, uv
docker compose up -d                 # pgvector/pgvector:pg16, localhost:5435
uv sync                              # pyproject.toml ([tool.uv] package = false)
cp .env.example .env                 # OPENAI_API_KEY 입력

# 1) 서버 (첫 기동 시 data/ 샘플 파일 생성 + 컬렉션 초기화)
uv run uvicorn src.main:app --port 8010        # Swagger: http://localhost:8010/docs

# 2) 과제 1~4 시연 (다른 터미널) -> docs/api/*.json 저장
uv run python scripts/run_demo.py --base http://localhost:8010

# 3) 단위 테스트 (API 키·DB 불필요)
uv run pytest -q
```

Windows 콘솔에서 한글 로그가 깨지면 `$env:PYTHONUTF8=1` 을 먼저 설정합니다.

### 프로젝트 구조

```
shared/
  core/config.py          pydantic-settings (LLM gpt-5-mini / reasoning_effort=low, 임베딩, DB, 임계치)
  core/logger.py          basicConfig(force=True)
  core/vector_store.py    get_llm / get_embeddings / get_vector_store / get_raw_db_connection (+DBConnection Protocol)
  schemas/response.py     APIResponse[T].ok() / .fail()
  exceptions.py           SharedException 계열 + 3단계 전역 예외 처리기
src/
  main.py                 FastAPI 앱, lifespan
  bootstrap/              샘플 데이터 원본 (사내 규정 12종, 상품 1,000건 생성기, Golden QA 22문항)
  chatbot/                과제 2: chunker · indexer · retriever · generator · router
  recommend/              과제 3: catalog · tokenizer · hybrid · personalized · router
  evaluation/             과제 4: pipelines · ragas_runner · diagnosis · service · router
scripts/run_demo.py       README 캡처 재현 스크립트
tests/test_core.py        단위 테스트 14개
data/                     lifespan 이 생성하는 샘플 파일 (policies/*.md, korean_products.json, golden_qa.json)
results/evaluations/      /v1/evaluations/run 결과 (회귀 검증 시 재사용 가능)
```

### 사용 데이터

과제 문서가 데이터를 제공하지 않으므로 가상의 회사 '한빛테크' 기준 샘플을 만들었고, lifespan 이 없으면 생성합니다.

- **사내 규정 12종** (HR·FINANCE·IT·GA 4개 부서): 근무·휴가, 인사평가, 복리후생, 교육훈련, 출장·경비, 법인카드, 구매·계약, 예산, 정보보안, IT 서비스·계정, 시설·자산, 출입 관리.
  각 문서에 `EXP-305`, `LV-07`, `SEC-L3` 같은 규정 코드 표가 있고, '분실 신고'처럼 여러 문서에 걸친 주제가 있어 키워드 검색과 다중 홉 검색의 차이가 드러납니다.
- **상품 1,000건** (`seed` 고정 생성): 6개 브랜드 × 7개 라인업 × CPU·GPU·RAM 파생 모델, 세대 접미사(V2, V3)까지 포함.
  모델코드 형식은 `ZEN-G15-R7-4070-32G` 이며, 베이스 모델(`ZEN-G15`) 하나에 파생 모델이 최대 18개 있습니다.
- **Golden QA 22문항**: exact_keyword 10 · single_hop 6 · multi_hop 6.

### LLM 모델

`shared/core/config.py` 의 기본값은 과제 요구대로 `gpt-5-mini` + `reasoning_effort="low"` 입니다.
시연에 쓴 OpenAI 계정에 gpt-5-mini 권한이 없어 `.env` 에 `LLM_MODEL=gpt-6-luna` 만 바꿔 실행했으며, 호출부 코드는 수정하지 않았습니다 (아래 로그의 `model=gpt-6-luna`).
이것이 과제 1 심화의 "환경변수 변경만으로 제공자 교체"를 그대로 보여 줍니다.

---

## 1. 공통 인프라

**구현 요약**

- **추상 타입 반환:** `get_llm()` → `BaseChatModel`, `get_embeddings()` → `Embeddings`, `get_vector_store()` → `VectorStore`, `get_raw_db_connection()` → `DBConnection`(Protocol).
  호출부는 벤더 클래스를 import 하지 않습니다.
- **환경변수로 교체:** `LLM_PROVIDER=openai|anthropic`, `VECTOR_STORE_BACKEND=pgvector|inmemory`.
- **PGVector 설정:** `DistanceStrategy.COSINE`, `use_jsonb=True`.
  DB URL 은 `postgres://`, `postgresql://` 어떤 형식이 와도 SQLAlchemy용(`postgresql+psycopg://`)과 psycopg용으로 변환합니다.
- **스레드 안전:** `get_vector_store()` 는 lock 으로 보호합니다. 동시 첫 호출 시 SQLAlchemy 테이블 중복 정의 오류가 나던 것을 수정했습니다.
- **3단계 예외 처리기:**

  | 단계 | 대상 | 응답 |
  |---|---|---|
  | 1 | `SharedException` 계열 (NotFound 404, InvalidRequest 400, DataSource 422, ExternalService 502, Database 503, Configuration 500) | 각 예외의 상태 코드 |
  | 2 | `RequestValidationError` | 422, 필드 경로별 `errors[]` |
  | 3 | 미처리 `Exception` | 500 |

  세 경우 모두 `APIResponse.fail` 형식입니다. 라우팅 404/405 도 같은 형식으로 맞췄습니다.
- **lifespan:** 샘플 파일 14개 생성 → DB 연결 확인 → `vector` 확장·컬렉션 2개 초기화 순으로 실행합니다.

### 서버 시작 시 lifespan 초기화 로그

```text
INFO:     Started server process [57584]
INFO:     Waiting for application startup.
2026-12-01 11:47:13 | INFO    | lifespan | ======================================================================
2026-12-01 11:47:13 | INFO    | lifespan | Enterprise RAG Platform 시작
2026-12-01 11:47:13 | INFO    | lifespan | LLM: provider=openai model=gpt-6-luna reasoning_effort=low
2026-12-01 11:47:13 | INFO    | lifespan | Embedding: provider=openai model=text-embedding-3-small
2026-12-01 11:47:13 | INFO    | lifespan | VectorStore: backend=pgvector db=postgresql://rag:***@localhost:5435/rag
2026-12-01 11:47:13 | INFO    | src.bootstrap.sample_data | 샘플 데이터 점검 완료: 총 14개 파일, 신규 생성 14개 ['policies/HR-001.md', 'policies/HR-002.md', 'policies/FIN-001.md', 'policies/FIN-002.md', 'policies/IT-001.md', 'policies/GA-001.md', 'policies/HR-003.md', 'policies/HR-004.md', 'policies/FIN-003.md', 'policies/FIN-004.md', 'policies/IT-002.md', 'policies/GA-002.md', 'korean_products.json', 'golden_qa.json']
2026-12-01 11:47:14 | INFO    | lifespan | DB 연결 확인: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) on x86_64-pc-linux-gnu
2026-12-01 11:47:16 | INFO    | shared.core.vector_store | VectorStore 준비: backend=pgvector collection=policy_documents
2026-12-01 11:47:16 | INFO    | lifespan | 컬렉션 준비 완료: policy_documents (저장된 벡터 0건)
2026-12-01 11:47:16 | INFO    | shared.core.vector_store | VectorStore 준비: backend=pgvector collection=korean_products
2026-12-01 11:47:16 | INFO    | lifespan | 컬렉션 준비 완료: korean_products (저장된 벡터 0건)
2026-12-01 11:47:16 | INFO    | lifespan | lifespan 초기화 완료 (2.98s)
2026-12-01 11:47:16 | INFO    | lifespan | ======================================================================
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8010 (Press CTRL+C to quit)
```

### 의도적 입력값 검증 실패 (422) → `APIResponse.fail`

`POST /v1/chatbot/ask` 에 `{"question": "", "department": "MARKETING", "top_k": 50}` 을 보내면 HTTP 422 가 나옵니다.

```json
{
  "success": false,
  "code": "VALIDATION_ERROR",
  "message": "요청 값 검증에 실패했습니다.",
  "data": null,
  "errors": [
    { "field": "body.question",   "message": "String should have at least 2 characters", "type": "string_too_short" },
    { "field": "body.department", "message": "Input should be 'HR', 'FINANCE', 'IT' or 'GA'", "type": "literal_error" },
    { "field": "body.top_k",      "message": "Input should be less than or equal to 10", "type": "less_than_equal" }
  ],
  "timestamp": "2026-12-01T02:47:20.798374+00:00"
}
```

```text
2026-12-01 11:47:20 | WARNING | shared.exceptions | [VALIDATION_ERROR] POST /v1/chatbot/ask -> 3 field error(s): ['body.question', 'body.department', 'body.top_k']
INFO:     127.0.0.1:53657 - "POST /v1/chatbot/ask HTTP/1.1" 422 Unprocessable Entity
```

### 캡처

**lifespan 초기화 로그**

![lifespan 초기화 로그](docs/images/01_lifespan.png)

**422 검증 실패 응답**

![422 검증 실패 응답](docs/images/02_validation_422.png)

---

## 2. 사내 규정 챗봇

**구현 요약**

- **청킹:** `RecursiveCharacterTextSplitter` 에 계층적 구분자를 씁니다. 순서는 조항(`\n## `) → 문단 → 목록 항목 → 줄 → 문장 → 어절입니다.
  각 청크 앞에 `[문서 제목 | 조항명]` 을 붙여 짧은 청크에서도 맥락을 유지합니다.
- **메타데이터:** `PolicyMetadata` 에 doc_id, title, department, version, effective_date, source, section, chunk_index, chunk_strategy, content_hash 를 담아 JSONB 에 저장합니다.
- **증분 인덱싱:**
  - `_fetch_existing_hashes()` 로 문서별 `{chunk_id: content_hash}` 를 먼저 조회합니다.
  - ID 와 해시가 같은 청크는 건너뛰어 임베딩 API 를 호출하지 않습니다.
  - 문서 수정으로 사라진 청크는 삭제해 Top-K 오염을 막습니다.
  - 커스텀 ID 는 `{doc_id}_{chunk_index}_{content_hash[:8]}` 입니다.
- **검색:** 부서 JSONB 필터 `{"department": {"$eq": ...}}` 와 `score_threshold` 를 함께 적용합니다 (`as_retriever(search_type="similarity_score_threshold")` 와 같은 조건).
- **답변 생성:**
  - `with_structured_output(CitedAnswerOutput)` 의 출력은 `answer`(문장별 `[n]`)와 `cited_numbers` 입니다.
  - `validate_citations()` 는 범위 밖 번호를 버리고, 본문 `[n]` 표기와 보고된 목록을 대조합니다.
  - 실제 인용된 번호의 메타데이터만 출처로 반환합니다.
  - 근거가 없으면 고정 문구와 `sources: []` 를 반환합니다.

### `/v1/chatbot/chunks/preview` — small(300) vs large(1000)

```json
{
  "documents": ["FIN-001"],
  "separators": ["\n## ", "\n\n", "\n- ", "\n", ". ", " ", ""],
  "small": { "chunk_size": 300,  "chunk_overlap": 45,  "total_chunks": 7, "avg_chunk_length": 215.1, "max_chunk_length": 316 },
  "large": { "chunk_size": 1000, "chunk_overlap": 150, "total_chunks": 2, "avg_chunk_length": 676.5, "max_chunk_length": 989 },
  "small.samples[0]": {
    "chunk_index": 0, "section": "출장 및 경비 처리 규정", "length": 221,
    "content": "[출장 및 경비 처리 규정 | 출장 및 경비 처리 규정]\n# 출장 및 경비 처리 규정\n\n## 제1조 (목적)\n이 규정은 ... \n## 제2조 (출장 승인)\n1. 국내 출장은 팀장, 해외 출장은 본부장의 사전 승인을 받아야 한다. ..."
  }
}
```

small 은 경비 코드 표가 3~4개 항목씩 나뉘어 코드 단위 검색 정밀도가 높고, large 는 조항 여러 개가 한 청크에 묶여 문맥은 풍부하지만 노이즈가 섞입니다.
인덱싱 기본값은 small 입니다 (전체 비교 결과: [docs/api/02_chunks_preview.json](docs/api/02_chunks_preview.json)).

### `/v1/chatbot/documents/index` — 1차 적재 후 재호출 시 `skipped_chunks`

1차 호출: `total_chunks=61, indexed_chunks=61, skipped_chunks=0` ([03_index_first.json](docs/api/03_index_first.json))

2차 호출 응답:

```json
{
  "success": true,
  "code": "SUCCESS",
  "message": "증분 인덱싱이 완료되었습니다.",
  "data": {
    "chunk_strategy": "small",
    "total_documents": 12,
    "total_chunks": 61,
    "indexed_chunks": 0,
    "skipped_chunks": 61,
    "deleted_chunks": 0,
    "embedding_calls_saved": 61,
    "documents": [
      { "doc_id": "FIN-001", "total_chunks": 7, "indexed_chunks": 0, "skipped_chunks": 7, "deleted_chunks": 0 },
      { "doc_id": "FIN-002", "total_chunks": 4, "indexed_chunks": 0, "skipped_chunks": 4, "deleted_chunks": 0 },
      "... (12개 문서)"
    ]
  }
}
```

```text
11:47:24 | INFO | src.chatbot.indexer | [index] 완료: docs=12 total=61 indexed=61 skipped=0 deleted=0
11:47:24 | INFO | src.chatbot.indexer | [index] 완료: docs=12 total=61 indexed=0 skipped=61 deleted=0
```

### `/v1/chatbot/ask` — 부서 필터 + 인용 출처 역매핑

`{"question": "해외 출장 가면 일비랑 숙박비는 얼마까지 나오나요?", "department": "FINANCE"}`

검색은 4건(`retrieved_count: 4`)이었지만 실제 인용된 [1], [3] 만 출처로 반환됩니다.

```json
{
  "question": "해외 출장 가면 일비랑 숙박비는 얼마까지 나오나요?",
  "department": "FINANCE",
  "answer": "해외 출장 일비는 1일 미화 80달러 정액으로 지급되며, 식비와 현지 교통비가 포함됩니다.[3] 숙박비는 1박 미화 250달러까지이며, 뉴욕·런던·도쿄는 1박 미화 350달러까지입니다.[1]",
  "sources": [
    { "citation_number": 1, "doc_id": "FIN-001", "title": "출장 및 경비 처리 규정", "department": "FINANCE",
      "section": "제3조 (경비 코드와 한도)", "chunk_index": 1, "relevance_score": 0.5507,
      "snippet": "## 제3조 (경비 코드와 한도)\n... EXP-301 국내 출장 숙박비: 서울·광역시 1박 120,000원 ..." },
    { "citation_number": 3, "doc_id": "FIN-001", "title": "출장 및 경비 처리 규정", "department": "FINANCE",
      "section": "제3조 (경비 코드와 한도)", "chunk_index": 2, "relevance_score": 0.504,
      "snippet": "- EXP-305 해외 출장 일비: 1일 미화 80달러 정액 지급, 식비와 현지 교통비 포함 ..." }
  ],
  "retrieved_count": 4,
  "cited_numbers": [1, 3]
}
```

**환각 방어**

| 요청 | 검색 | 결과 |
|---|---|---|
| 같은 질문 + `department: "IT"` | Pre-filter + 임계치로 0건 | 고정 문구, `sources: []` |
| "회사 주차장 월 정기권 가격은?" (규정에 없음) | 4건 | LLM 이 근거 없음 판단, 고정 문구, `sources: []`, `cited_numbers: []` |

고정 문구: `"제공된 사내 규정에서 질문에 대한 근거를 찾을 수 없습니다. 정확한 내용은 담당 부서에 문의해 주세요."`

### 캡처

**chunks/preview**

![chunks/preview](docs/images/03_chunks_preview.png)

**documents/index 1차**

![documents/index 1차](docs/images/04_index_first.png)

**documents/index 2차 (skipped_chunks)**

![documents/index 2차 (skipped_chunks)](docs/images/05_index_second.png)

**ask — 인용 출처**

![ask — 인용 출처](docs/images/06_ask.png)

**ask — 근거 없음**

![ask — 근거 없음](docs/images/07_ask_no_evidence.png)

---

## 3. 하이브리드 상품 추천

**구현 요약**

- **카탈로그 동기화:**
  - `KoreanProductMetadata` 로 검증하고, 파일 안 중복 ID 를 제거합니다.
  - DB 에 이미 있는 ID 는 건너뜁니다.
  - 100건 단위 `add_documents(ids=product_id)` 로 적재합니다.
  - 중간 배치가 실패해도 재호출하면 이어서 적재됩니다.
- **모델코드 토크나이저** (`src/recommend/tokenizer.py`): `ZEN-G15-R7-4070-32G` 에서 아래 토큰을 모두 만듭니다.

  | 종류 | 토큰 |
  |---|---|
  | 전체 일련번호 | `zen-g15-r7-4070-32g`, 붙여쓰기형 `zeng15r7407032g` |
  | 단계별 접두 | `zen-g15`(베이스), `zen-g15-r7`, `zen-g15-r7-4070` |
  | 구성요소 | `zen`, `g15`, `r7`, `4070`, `32g` |

  한국어는 kiwipiepy 형태소(명사·외래어·숫자)를 씁니다.
- **가중치 RRF:** `RRF(d) = Σ w_i / (k + rank_i(d))`, k=60. 신호는 세 가지입니다.

  | 신호 | 가중치 |
  |---|---|
  | BM25 | 0.5 (질의에 모델코드가 있으면 0.8) |
  | PGVector 코사인 | 0.5 (모델코드 질의면 0.2) |
  | 모델코드 일치 | 1.0 (질의 코드와 완전 일치 → 접두 일치 순으로 순위) |

- **Pre-filtering:** 카테고리 `$eq`, 예산 `$lte` 를 PGVector JSONB 필터와 BM25 후보 마스크에 똑같이 적용합니다.
- **개인화 추천 파이프라인:**
  1. 활동 로그(조회·장바구니·구매 ID, 검색어, 리뷰 메모)를 카탈로그와 연결해 요약합니다.
  2. `RewrittenQueryOutput` 으로 이원화합니다. `keyword_query` 는 BM25, `semantic_query` 는 벡터 검색에 쓰고, 요구 CPU·GPU·RAM·관심 라인업·예산도 함께 뽑습니다.
  3. 하이브리드 RRF 로 후보를 만듭니다.
  4. **1단계 Re-ranking:** 모델코드 구성요소(CPU·GPU·RAM·베이스 모델)를 요구조건과 직접 대조한 `spec_match_score` 로 정렬해, 파생 모델 중 정확히 일치하는 것을 1위로 올립니다.
  5. **2단계 Re-ranking:** LLM `RerankOutput` 으로 최종 순서, 1줄 하드웨어 요약, 활동 로그와 리뷰를 연결한 추천 사유를 만듭니다.
     `candidate_index` 는 범위와 중복을 검증해 엉뚱한 상품이 매핑되지 않게 합니다.

### `/v1/recommend/catalog/sync` — 1,000건 적재 → 2차 호출 1,000건 스킵

```json
{"total_in_file":1000,"valid_products":1000,"invalid_rows":0,"duplicate_in_file":0,"skipped_existing":0,"inserted":1000,"batch_size":100,"batches":10,"elapsed_sec":8.73}
{"total_in_file":1000,"valid_products":1000,"invalid_rows":0,"duplicate_in_file":0,"skipped_existing":1000,"inserted":0,"batch_size":100,"batches":0,"elapsed_sec":0.03}
```

```text
11:47:27 | INFO | src.recommend.catalog | [catalog/sync] 파일 1000건, 유효 1000건, 기존 적재 0건 스킵, 신규 1000건
11:47:28 | INFO | src.recommend.catalog | [catalog/sync] batch 1/10: 100건 적재 (누적 100/1000)
11:47:29 | INFO | src.recommend.catalog | [catalog/sync] batch 2/10: 100건 적재 (누적 200/1000)
   ...
11:47:35 | INFO | src.recommend.catalog | [catalog/sync] batch 9/10: 100건 적재 (누적 900/1000)
11:47:36 | INFO | src.recommend.catalog | [catalog/sync] batch 10/10: 100건 적재 (누적 1000/1000)
11:47:36 | INFO | src.recommend.catalog | [catalog/sync] 파일 1000건, 유효 1000건, 기존 적재 1000건 스킵, 신규 0건
11:47:36 | INFO | src.recommend.catalog | [catalog/sync] 신규 상품 없음 - 1000건 전부 스킵
```

### `/v1/recommend/search/hybrid` — 특정 모델코드 1위

`{"query": "ZEN-G15-R7-4070-32G"}` → `model_code_detected: true`, `weights: {bm25: 0.8, vector: 0.2, model_code: 1.0}`

| rank | model_code | price | rrf_score | bm25_rank | vector_rank | model_code_rank |
|---|---|---|---|---|---|---|
| **1** | **ZEN-G15-R7-4070-32G** | 2,780,000 | 0.032787 | 1 | 1 | 1 |
| 2 | ZEN-G15-R7-4060-32G | 2,370,000 | 0.015924 | 3 | 2 | – |
| 3 | ZEN-G15-R7-4070-16G | 2,460,000 | 0.015844 | 2 | 8 | – |
| 4 | ZEN-G15-R7-4050-32G | 2,130,000 | 0.015485 | 4 | 7 | – |
| 5 | ZEN-G15-R7-4050-16G | 1,880,000 | 0.015206 | 5 | 9 | – |

2~5위는 같은 라인업(`ZEN-G15-R7`)의 GPU·RAM 파생 모델입니다. 접두 토큰 덕분에 BM25 가 라인업 전체를 묶어서 찾습니다.

**검증** (무작위 200개 모델코드 질의, 개발 중 측정, 1위 적중률)

| 방식 | 1위 적중률 |
|---|---|
| 벡터 단독 | 56/200 |
| BM25 단독 | 200/200 |
| BM25+벡터 RRF (0.8/0.2) | 169/200 |
| + 모델코드 일치 신호 | **200/200** |

벡터만 1위인 형제 모델이 RRF 에서 역전하던 문제를 세 번째 신호로 해결했습니다.

**Pre-filter 예시:** `{"query": "가벼운 사무용 노트북", "category": "노트북", "max_price": 1000000}` →
`filters = {"$and": [{"category": {"$eq": "노트북"}}, {"price": {"$lte": 1000000}}]}`, 결과 5건 모두 노트북이고 1,000,000원 이하입니다 ([12_hybrid_prefilter.json](docs/api/12_hybrid_prefilter.json)).

### `/v1/recommend/personalized`

요청 ([docs/api/13_personalized.json](docs/api/13_personalized.json)):
- **질의:** "지금 보던 제니스 G15 라인업에서 RTX 4070에 램 32GB 짜리로 추천해줘. 발열 덜한 거면 좋겠어"
- **활동 로그:**
  - 조회: `ZEN-G15-R7-4060-16G`, `ZEN-G15-I7-4070-16G`, `AST-G15-R7-4070-32G`
  - 장바구니: `ZEN-G15-R7-4060-16G`
  - 검색어: "RTX 4070 노트북", "라이젠7 게이밍"
  - 리뷰 메모: "팬 소음 큰 제품은 싫음", "배그 프레임 안정적인지 중요"
- **예산:** 3,000,000원

```json
"rewritten": {
  "keyword_query": "ZEN-G15 R7 4070 32GB",
  "semantic_query": "제니스 G15 라인업에서 RTX 4070과 램 32GB를 갖추고, 발열과 팬 소음이 적으면서 배그 프레임이 안정적인 게이밍 노트북을 찾고 있습니다.",
  "category": "게이밍노트북", "required_cpu": "R7", "required_gpu": "4070", "min_ram_gb": 32, "preferred_base_model": "ZEN-G15"
},
"applied_filters": {"$and": [{"category": {"$eq": "게이밍노트북"}}, {"price": {"$lte": 3000000}}]},
"candidate_count": 34,
"stage1_order": ["ZEN-G15-R7-4070-32G", "ZEN-G15-R7-4070-16G", "ZEN-G15-I7-4070-32G", "ZEN-G15-R7-4060-32G", "ZEN-G15-R7-4050-32G"],
"recommendations": [
  { "rank": 1, "model_code": "ZEN-G15-R7-4070-32G", "price": 2780000, "spec_match_score": 1.0,
    "one_line_spec": "라이젠7 8845HS / RTX 4070 / 32GB / 1024GB / 15.6\" / 2.35kg",
    "reason": "최근 조회한 ZEN-G15 R7/RTX 4060/16GB와 장바구니 모델의 상위 구성에 해당하며, 요청한 R7·RTX 4070·32GB를 모두 충족합니다. 리뷰에서 배그 옵션 높음에서도 프레임이 안정적이라고 확인되지만, 발열이나 팬 소음에 대한 구체적인 평가는 없습니다." },
  { "rank": 2, "model_code": "ZEN-G15V3-R7-4070-32G", "price": 2480000, "spec_match_score": 0.75, "one_line_spec": "라이젠7 8845HS / RTX 4070 / 32GB / 1024GB / 15.6\" / 2.35kg", "reason": "검색어 ‘RTX 4070 노트북’과 ‘라이젠7 게이밍’에 맞는 구성이고 ..." },
  { "rank": 3, "model_code": "ZEN-G15V2-R7-4070-32G", "price": 2660000, "spec_match_score": 0.75, "one_line_spec": "라이젠7 8845HS / RTX 4070 / 32GB / 1024GB / 15.6\" / 2.35kg", "reason": "요청한 R7·RTX 4070·32GB 구성으로 ..." }
]
```

같은 라인업의 파생 모델 18개 중 CPU·GPU·RAM 이 모두 일치하는 `ZEN-G15-R7-4070-32G` 가 1단계(`spec_match_score` 1.0)와 2단계 모두에서 1위입니다.
추천 사유는 조회·장바구니 모델코드, 검색어, 리뷰 메모를 직접 언급하고, 리뷰에 근거가 없는 '발열' 항목은 없다고 밝힙니다.

### 캡처

**catalog/sync 로그**

![catalog/sync 로그](docs/images/08_catalog_sync_log.png)

**catalog/sync 응답 (1차/2차)**

![catalog/sync 응답 (1차/2차)](docs/images/09_catalog_sync_response.png)

**search/hybrid — 모델코드 1위**

![search/hybrid — 모델코드 1위](docs/images/10_hybrid_rank1.png)

**search/hybrid — Pre-filter**

![search/hybrid — Pre-filter](docs/images/11_hybrid_prefilter.png)

**personalized**

![personalized](docs/images/12_personalized.png)

---

## 4. RAGAS 평가 및 회귀 검증

**구현 요약**

- **Golden QA 22문항** (`data/golden_qa.json`)
  - exact_keyword 10: `EXP-305`, `SR-P2`, `ZONE-C` 처럼 코드가 핵심인 질의
  - single_hop 6
  - multi_hop 6: 예) 노트북 분실 → 정보보안(신고 기한·등급) + 자산관리(변상)
- **평가 대상 파이프라인 2종** (생성기와 최종 Top-K=3 은 같고, 검색만 다름)

  | 모드 | 구성 |
  |---|---|
  | `vector_only` (Baseline) | PGVector 코사인 Top-3 |
  | `hybrid_rerank` (Improved) | BM25 + 벡터 각 10건 → 가중치 RRF → LLM 2단계 Re-ranking → Top-3 |

- **RAGAS 연동:**
  - HuggingFace `Dataset.from_dict({user_input, response, retrieved_contexts, reference})` 로 데이터셋을 구성합니다.
  - judge 는 `LangchainLLMWrapper` + `LangchainEmbeddingsWrapper` 입니다.
  - 지표는 `context_precision`, `context_recall`, `faithfulness`, `answer_relevancy` 입니다.
  - `raise_exceptions=False` 를 적용하고, NaN 은 `null` 로 정제해 `nan_counts` 로 보고합니다.
- **호환성 패치** (`src/evaluation/ragas_runner.py`)
  1. ragas 0.2.15 가 import 하는 `langchain_community.chat_models.vertexai` 가 최신 langchain-community 에 없어 `ModuleNotFoundError` 가 납니다.
     RAGAS import 전에 stub 모듈을 주입합니다 (로그 `[ragas] 호환성 stub 패치 적용`). 단위 테스트로도 검증합니다.
  2. RAGAS 는 judge 에 `temperature=1e-8` 을 강제하는데, gpt-5 계열 추론 모델은 이를 400 오류로 거부합니다.
     `get_temperature()` 를 1.0 으로 고정한 래퍼로 해결합니다.
- **진단** (`src/evaluation/diagnosis.py`): 지표 조합으로 분기합니다.

  | 조건 | 판정 | 처방 |
  |---|---|---|
  | Low Recall | `RETRIEVAL_FAILURE` | BM25 가중치 상향, Pre-filtering, 1차 K 확대 |
  | Recall 정상 + Low Precision | `RANKING_FAILURE` | 2단계 Re-ranking, Top-K 축소 |
  | Low Faithfulness | `HALLUCINATION` | 시스템 프롬프트·스키마 인용 강제 |
  | Low Recall + Low Faithfulness | (복합) | 검색 보강 + 고정 문구·임계치 상향 |
  | Low Answer Relevancy | `ANSWER_RELEVANCY_FAILURE` | Query Rewrite, 답변 형식 지시 |
  | 지표 결측 | `METRIC_MISSING` | judge 오류 확인 후 재평가 |

- **임계치:** context_precision, context_recall, faithfulness 는 0.7 입니다. answer_relevancy 는 0.5 로 보정했습니다 (아래 '한계' 참고).

### `/v1/evaluations/dataset`

`{"total": 22, "by_query_type": {"exact_keyword": 10, "single_hop": 6, "multi_hop": 6}, "items": [...]}` ([14_eval_dataset.json](docs/api/14_eval_dataset.json))

### `/v1/evaluations/run` — vector_only 실행 시 `RETRIEVAL_FAILURE` 진단

평균은 `context_precision 0.7917 · context_recall 0.9091 · faithfulness 0.9091 · answer_relevancy 0.6929`, NaN 은 0건입니다.
진단 결과는 `PASS 12 · RANKING_FAILURE 5 · RETRIEVAL_FAILURE 3 · HALLUCINATION 3 · ANSWER_RELEVANCY_FAILURE 4` 입니다.

`RETRIEVAL_FAILURE` 샘플 (GQA-13, multi_hop):

```json
{
  "qa_id": "GQA-13",
  "question": "업무용 노트북을 분실하면 언제까지 어디에 신고해야 하고, 어떤 보안사고 등급이며, 변상은 어떻게 하나요?",
  "retrieved_chunks": ["IT-001_4_a935ff9e", "IT-001_5_b706651a", "IT-001_3_d99268d4"],
  "source_hit": false,
  "scores": { "context_precision": 0.5, "context_recall": 0.5, "faithfulness": 0.0, "answer_relevancy": 0.0 },
  "diagnosis": {
    "primary_failure": "RETRIEVAL_FAILURE",
    "failure_types": ["RETRIEVAL_FAILURE", "HALLUCINATION", "ANSWER_RELEVANCY_FAILURE"],
    "prescriptions": [
      "[Low Recall + Low Faithfulness] 근거 없이 답을 지어냄 -> 검색 보강과 함께 '문맥 밖 추측 금지·근거 없으면 고정 문구' 규칙과 score_threshold 상향.",
      "[Low Recall] 1차 검색에서 정답 근거가 누락됨 -> BM25 가중치 상향(규정 코드·고유명사 질의), 부서·문서 메타데이터 Pre-filtering 적용, 1차 후보 수(First-stage K) 확대.",
      "[Low Answer Relevancy] 질문 의도와 답변 불일치(동문서답·과잉 답변·근거 없음 응답) -> Query Rewrite, 질문 항목별로 답하도록 답변 형식 지시."
    ]
  }
}
```

벡터 검색은 IT-001(정보보안) 청크 3개만 가져와서, 변상 기준이 있는 GA-001(자산관리)을 놓쳤습니다.
같은 문항을 hybrid_rerank 로 돌리면 `1.00/1.00/1.00/0.82` 로 PASS 입니다.

**샘플별 결과** (precision / recall / faithfulness / relevancy)

| 문항 | 유형 | vector_only | 진단 | hybrid_rerank | 진단 |
|---|---|---|---|---|---|
| GQA-01 | exact | 0.33/1.00/1.00/0.62 | RANKING | 1.00/1.00/1.00/0.62 | PASS |
| GQA-05 | exact | 0.50/1.00/1.00/0.62 | RANKING | 1.00/1.00/1.00/0.63 | PASS |
| GQA-07 | single | 0.50/1.00/1.00/0.40 | RANKING | 1.00/1.00/1.00/0.40 | RELEVANCY |
| GQA-13 | multi | 0.50/0.50/0.00/0.00 | **RETRIEVAL** | 1.00/1.00/1.00/0.82 | PASS |
| GQA-14 | multi | 0.50/1.00/1.00/0.87 | RANKING | 1.00/1.00/1.00/0.88 | PASS |
| GQA-15 | multi | 0.58/1.00/1.00/0.86 | RANKING | 1.00/1.00/1.00/0.86 | PASS |
| GQA-21 | multi | 0.50/0.50/1.00/0.92 | **RETRIEVAL** | 0.83/0.50/0.83/0.00 | RETRIEVAL |
| GQA-22 | multi | 0.00/0.00/0.50/0.00 | **RETRIEVAL** | 1.00/1.00/1.00/0.52 | PASS |
| GQA-12 | multi | 1.00/1.00/1.00/0.88 | PASS | 0.50/1.00/1.00/0.87 | RANKING |

나머지 13문항은 두 모드 모두 PASS 이거나 같은 진단입니다. 전체: [15](docs/api/15_eval_run_vector_only.json), [16](docs/api/16_eval_run_hybrid_rerank.json).

### `/v1/evaluations/regression` — `improvement_delta`, `regression_passed: true`

```json
{
  "baseline_vector_only": {
    "mode": "vector_only", "sample_count": 22,
    "averages": { "context_precision": 0.7917, "context_recall": 0.9091, "faithfulness": 0.9091, "answer_relevancy": 0.6929 },
    "failure_counts": { "RANKING_FAILURE": 5, "PASS": 12, "HALLUCINATION": 3, "ANSWER_RELEVANCY_FAILURE": 4, "RETRIEVAL_FAILURE": 3 }
  },
  "improved_hybrid_rerank": {
    "mode": "hybrid_rerank", "sample_count": 22,
    "averages": { "context_precision": 0.9697, "context_recall": 0.9773, "faithfulness": 0.9697, "answer_relevancy": 0.7097 },
    "failure_counts": { "PASS": 17, "HALLUCINATION": 1, "ANSWER_RELEVANCY_FAILURE": 3, "RANKING_FAILURE": 1, "RETRIEVAL_FAILURE": 1 }
  },
  "improvement_delta": { "context_precision": 0.178, "context_recall": 0.0682, "faithfulness": 0.0606, "answer_relevancy": 0.0168 },
  "improvement_delta_by_query_type": {
    "exact_keyword": { "context_precision": 0.1167, "context_recall": 0.0,  "faithfulness": 0.0,    "answer_relevancy": -0.0095 },
    "single_hop":    { "context_precision": 0.0833, "context_recall": 0.0,  "faithfulness": 0.0,    "answer_relevancy": 0.006 },
    "multi_hop":     { "context_precision": 0.375,  "context_recall": 0.25, "faithfulness": 0.2222, "answer_relevancy": 0.0715 }
  },
  "regressed_metrics": [],
  "regression_passed": true,
  "criteria": "4개 지표 모두 산출 + 어떤 지표도 0.02 초과 하락 없음 + 평균 개선폭 > 0"
}
```

4개 지표가 모두 올랐고 PASS 는 12건에서 17건으로 늘었습니다.
개선은 multi_hop 에서 가장 큽니다 (precision +0.375, recall +0.25, faithfulness +0.22).
exact_keyword 는 벡터도 정답 청크를 Top-3 안에는 넣었지만 순위가 밀렸던 경우라 precision 만 올랐습니다.

시연에서는 `{"reuse_latest_runs": true}` 로 직전 두 `/run` 결과(`results/evaluations/`)를 재사용했습니다. 이 값을 `false`(기본)로 두면 두 모드를 새로 평가합니다.

### 캡처

**evaluations/dataset**

![evaluations/dataset](docs/images/13_eval_dataset.png)

**evaluations/run — vector_only RETRIEVAL_FAILURE**

![evaluations/run — vector_only RETRIEVAL_FAILURE](docs/images/14_eval_run_vector_only.png)

**evaluations/regression — regression_passed: true**

![evaluations/regression — regression_passed: true](docs/images/15_regression.png)

### 한계와 해석

- **answer_relevancy 임계치 보정 (0.7 → 0.5):** 이 지표는 답변에서 역생성한 질문과 원 질문의 임베딩 코사인 유사도입니다.
  text-embedding-3-small 로 측정하면 한국어는 같은 뜻 문장 쌍이 0.40~0.73, 무관한 쌍이 0.11~0.16 으로 값이 낮게 압축됩니다 (3-large 도 비슷).
  예를 들어 GQA-07 은 정답이고 faithfulness 1.0 인데도 0.40 이 나옵니다.
  그래서 이 지표만 0.5 로 보정했고, 남은 `ANSWER_RELEVANCY_FAILURE` 의 일부는 측정 한계입니다.
- **judge 변동:** 추론 모델은 temperature 1 만 허용해서 judge 출력이 확률적입니다.
  같은 문맥에서 단일 문장 정답의 context_recall 이 0/1 로 흔들리는 것을 확인했습니다 (4회 중 1회 0).
  회귀 판정은 22문항 평균과 0.02 허용폭으로 하며, 문항 단위 진단은 참고용입니다.
- 샘플 코퍼스는 61청크 규모입니다. 이보다 작으면 벡터 단독도 거의 다 맞혀서 비교가 되지 않기 때문에, 부서 간 주제가 겹치는 문서 12종으로 구성했습니다.

---

## 채점 기준 대응

| 기준 | 위치 |
|---|---|
| uv `package = false`, `reasoning_effort` | [pyproject.toml](pyproject.toml), [shared/core/config.py](shared/core/config.py) |
| 추상 타입 팩토리, Protocol, cosine/JSONB | [shared/core/vector_store.py](shared/core/vector_store.py) |
| `APIResponse[T]`, 3단계 예외 처리기, lifespan | [shared/schemas/response.py](shared/schemas/response.py), [shared/exceptions.py](shared/exceptions.py), [src/main.py](src/main.py) |
| 계층 구분자 청킹, SHA-256 증분 적재, 커스텀 ID | [src/chatbot/chunker.py](src/chatbot/chunker.py), [src/chatbot/indexer.py](src/chatbot/indexer.py) |
| 부서 JSONB 필터·임계치, 인용 역매핑, 환각 방어 | [src/chatbot/retriever.py](src/chatbot/retriever.py), [src/chatbot/generator.py](src/chatbot/generator.py), [src/chatbot/service.py](src/chatbot/service.py) |
| 100건 배치 증분 적재 | [src/recommend/catalog.py](src/recommend/catalog.py) |
| 모델코드 토크나이저, 가중치 RRF, `$eq`/`$lte` | [src/recommend/tokenizer.py](src/recommend/tokenizer.py), [src/recommend/hybrid.py](src/recommend/hybrid.py) |
| 이원화 Query Rewrite, 2단계 Re-ranking, 1줄 스펙·사유 | [src/recommend/personalized.py](src/recommend/personalized.py) |
| 모드별 수집, RAGAS 래퍼·Dataset, stub 패치 | [src/evaluation/pipelines.py](src/evaluation/pipelines.py), [src/evaluation/ragas_runner.py](src/evaluation/ragas_runner.py) |
| 실패 진단·처방, 회귀 검증 | [src/evaluation/diagnosis.py](src/evaluation/diagnosis.py), [src/evaluation/service.py](src/evaluation/service.py) |
