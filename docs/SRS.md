# 모아(moa) SRS — 소프트웨어 요구사항 명세

- 문서 버전: v0.1 (2026-11-20)
- 상태: 초안, 사용자 검토 대기
- 기준 문서: [PRD.md](PRD.md) v0.1

---

## 1. 목적과 범위

이 문서는 PRD의 기능을 **무엇을, 어떤 조건에서, 어떻게 확인할지** 수준으로 정리한다.
범위는 v0.1~v0.3 전체이고, 각 요구사항에 버전을 붙인다. 구현은 v0.1부터 한다.

## 2. 용어

| 용어 | 뜻 |
|---|---|
| 자료(Item) | 저장 단위 하나. 링크·메모·파일·문서 모두 자료다 |
| 원문(Content) | 저장 당시의 원본과 추출한 본문. **절대 수정하지 않는다** |
| AI 결과(Enrichment) | 요약·태그·카테고리 등 AI가 만든 값. 버전이 쌓인다 |
| 조각(Chunk) | 검색과 출처 표시를 위해 본문을 300~800자 단위로 나눈 것 |
| 작업(Job) | 저장 뒤에 서버가 처리하는 일 하나 (추출, AI 정리, 색인 등) |
| AI 호출기 | `claude -p`를 실행해 구독으로 Claude를 쓰는 부품 |

## 3. 시스템 구성

```
브라우저(HTMX 화면) ──HTTP──> FastAPI 서버 (127.0.0.1)
                                │
          ┌─────────────────────┼─────────────────────────┐
          │ 접수(저장 API)       │ 작업 처리기(백그라운드)     │ 검색
          │ 원문만 즉시 저장      │ 큐에서 하나씩 꺼내 처리      │ 단어+의미 → 순위 합치기
          ▼                     ▼                          ▼
     SQLite (moa.db)   ← 자료·원문·AI 결과·이력·작업·색인(FTS5, 벡터)
     data/archive/     ← 페이지 사본(HTML), 업로드 파일
          │
          ├─ AI 호출기 → `claude -p` (구독)             : 요약·분류·답변·문서
          └─ 임베딩기 → 로컬 모델(Ollama bge-m3 등, v0.2) : 의미 검색
```

### 3.1 설계 원칙
- **접수와 처리 분리**: 저장 API는 원문을 DB에 넣고 작업만 등록한 뒤 바로 응답한다. 느린 일(페이지 받기, AI, 임베딩)은 작업 처리기가 한다. AI가 실패해도 저장은 남는다.
- **가벼운 헥사고날 구조**: 핵심 로직(도메인·유스케이스)은 바깥 기술을 모른다. 바깥 기술은 포트(인터페이스) 뒤의 어댑터로 붙인다. 테스트에서는 가짜 어댑터로 바꿔 끼운다.
- **입력 검증은 입구에서**: 링크 형식, 파일 크기·종류, 가져오기 파일 형식은 저장 API에서 검사하고 거절 이유를 돌려준다.
- **원문 불변, 결과는 버전으로**: 원문은 한 번 쓰면 끝. AI 결과와 사용자 수정은 새 버전으로 쌓는다.

### 3.2 포트(인터페이스) 목록
| 포트 | 하는 일 | v0.1 어댑터 | 테스트용 |
|---|---|---|---|
| `PageFetcher` | URL에서 HTML 받기 | httpx | 고정 HTML 반환 |
| `ContentExtractor` | HTML·PDF·txt에서 제목·본문 추출 | trafilatura, pypdf | 고정 결과 |
| `Archiver` | 페이지 사본 저장 | 파일 저장 | 메모리 |
| `LLM` | 구조화된 AI 작업 실행 | `ClaudeCodeLLM` (`claude -p`) | `FakeLLM` (정해진 JSON) |
| `Embedder` | 글을 벡터로 | `NullEmbedder` (v0.1) / `OllamaEmbedder` (v0.2) | 고정 벡터 |
| `Repository` | 자료·이력 저장 | SQLite | SQLite 메모리 DB |
| `SearchIndex` | 단어·벡터 색인과 조회 | FTS5 / sqlite-vec | 같은 SQLite 메모리 DB |
| `Clock` | 현재 시각 | 시스템 시계 | 고정 시계 |

## 4. 실행 환경

| 항목 | 요구사항 |
|---|---|
| OS | macOS (현재 맥북: Intel i9, 16GB, macOS 26.7) |
| 언어 | Python 3.12 이상 (설치된 3.14로 시작하고, 패키지 호환이 안 되면 3.12로 낮춤) |
| 웹 | FastAPI + Uvicorn, Jinja2 템플릿 + HTMX (빌드 도구 없음) |
| DB | SQLite 3.4x, WAL 모드, FTS5. 벡터는 sqlite-vec (v0.2) |
| AI | Claude Code CLI 2.1.x, claude.ai 구독 로그인 상태 |
| 데이터 위치 | `MOA_DATA_DIR` (기본 `~/MoaData`). 이 폴더 하나만 복사하면 다른 맥으로 옮겨짐 |
| 저장소 | GitHub 비공개 저장소. 데이터 폴더는 저장소에 넣지 않음 |

## 5. 데이터 모델 (요약)

| 테이블 | 주요 칸 | 비고 |
|---|---|---|
| `items` | id, kind(link/note/file/document), status, source_url, canonical_url, created_at, saved_count, last_opened_at, deleted_at | 상태: received → extracted → enriched → indexed / failed |
| `captures` | id, item_id, channel(input/drop/import/extension/share), raw_payload, captured_at, import_batch_id | 같은 자료를 여러 번 저장한 기록 |
| `contents` | item_id, title, text, html_path, file_path, lang, content_hash, extracted_at | **불변** |
| `enrichments` | id, item_id, version, model, title, summary_short, summary_long, item_type, category_id, entities_json, created_at | AI 결과 버전 |
| `field_overrides` | item_id, field, value, edited_at | 사용자가 직접 고친 값. 화면에는 이 값이 AI 결과보다 우선 |
| `tags`, `item_tags` | name, source(ai/user) | 태그 이름 정규화(공백·대소문자) |
| `categories` | id, parent_id, name, description, created_by(ai/user) | 2단계 |
| `notes` | item_id, body_md, updated_at | 자료당 메모 |
| `highlights` | item_id, chunk_id, start, end, text, note | v0.2 |
| `documents`, `document_versions` | id, title / doc_id, version, body_md, author(user/ai), created_at | 문서도 `items`에 kind=document로 등록되어 검색됨 |
| `citations` | doc_version_id, ref_no, item_id, chunk_id | 문서·답변의 출처 |
| `chunks` | id, item_id, ord, text, char_start, char_end | 출처 표시 단위 |
| `chunks_fts` | FTS5 가상 테이블 (제목·본문·요약·메모·태그 + 한국어 색인 칸) | §6.3 |
| `chunk_vectors` | sqlite-vec 가상 테이블 (chunk_id, embedding) | v0.2 |
| `jobs` | id, item_id, type, priority, state, attempts, run_after, last_error | 작업 큐 |
| `ai_calls` | id, task, model, duration_ms, input_tokens, output_tokens, est_cost_usd, ok, error_kind, created_at | 사용량 보기 |
| `history` | id, entity, entity_id, field, before, after, actor(ai/user), at | 되돌리기용 |
| `settings` | key, value | 모델·속도·요약 길이 등 |

## 6. 처리 방식 상세

### 6.1 저장 후 처리 순서
```
received ─▶ fetch(링크일 때) ─▶ extract ─▶ archive ─▶ dedupe ─▶ enrich(AI) ─▶ chunk·FTS 색인 ─▶ embed(v0.2) ─▶ indexed
```
- 각 단계는 별도 작업이다. 실패하면 그 단계만 다시 시도한다 (지수 대기: 1분, 5분, 30분, 2시간 → 실패 표시).
- AI 단계가 실패해도 본문 FTS 색인은 먼저 해서 **단어 검색은 바로 되게** 한다.
- 우선순위: 사용자가 방금 저장한 것(높음) > 다시 처리 요청(중간) > 가져오기 묶음(낮음).

### 6.2 AI 호출기 규격 (`ClaudeCodeLLM`)

2026-11-20에 아래 형태로 구독 호출이 되는 것을 확인했다 (Haiku, 약 3초, 입력 약 1.2k 토큰, 인증 `claude.ai`).

```bash
claude -p "<작업 지시>" \
  --model <haiku|sonnet|opus> \
  --system-prompt "<모아 전용 지시>" \
  --tools "" \
  --setting-sources "" \
  --strict-mcp-config \
  --disable-slash-commands \
  --no-session-persistence \
  --output-format json \
  --json-schema '<작업별 JSON 스키마>'
# 자료 본문은 stdin으로 넣는다. 실행 위치(cwd)는 빈 전용 폴더.
```

| 요구 | 내용 |
|---|---|
| AI-1 | `ANTHROPIC_API_KEY`가 환경에 있으면 지우고 실행한다 (구독만 사용). `--bare`는 구독 로그인을 쓰지 않으므로 사용 금지 |
| AI-2 | 개인 설정·훅·MCP·스킬·도구를 모두 끈다(위 옵션). 내 Claude Code 메모리나 훅이 모아 작업에 섞이면 안 된다 |
| AI-3 | 결과는 `structured_output`만 쓴다. 없으면 실패로 보고 `result` 문구를 `last_error`에 남긴다 |
| AI-4 | 한 번 호출에 시간 제한 120초(문서 쓰기 300초). 넘으면 프로세스를 끝내고 재시도 |
| AI-5 | 동시 실행 기본 1개(설정으로 2개까지) |
| AI-6 | 한도 초과로 보이는 오류는 `error_kind=rate_limit`로 분류하고 큐 전체를 일정 시간 쉰다. 정확한 오류 문구는 스파이크에서 확인(§11) |
| AI-7 | 짧은 자료(본문 1,500자 이하)는 최대 10개를 묶어 한 번에 분류한다 |
| AI-8 | 긴 본문은 앞부분과 소제목 위주로 최대 약 3만 자까지만 넣고, 넣은 범위를 기록한다 |
| AI-9 | 모든 호출을 `ai_calls`에 기록한다 (`total_cost_usd`는 구독에서는 실제 청구액이 아닌 추정치로 표시) |

작업별 기본 모델 (설정에서 변경 가능):

| 작업 | 기본 모델 | 출력 |
|---|---|---|
| `enrich` 요약·태그·카테고리 | haiku | title, summary_short, summary_long, tags[], category{path, is_new}, item_type, lang, entities[] |
| `parse_query` 검색어 해석 | haiku | keywords[], rewritten_query, date_from, date_to, kinds[], categories[], intent(find/answer) |
| `answer` 출처 답변 | sonnet | answer_md, citations[{ref, chunk_id}] |
| `write_doc` 문서 쓰기·다듬기 | sonnet | title, body_md, citations[] |
| `reorganize` 정리 제안 | sonnet | merges[], renames[], duplicates[] |

분류 품질을 위한 입력: 현재 카테고리 목록, 많이 쓰는 태그 상위 200개, 사용자가 최근 고친 사례 최대 20개.

### 6.3 단어 검색과 한국어

- SQLite FTS5 기본 토크나이저는 한국어 조사("사례를", "사례는")를 떼지 못하고, trigram 토크나이저는 **3글자 미만 검색어("사례")를 찾지 못한다**.
- 그래서 색인 칸을 두 개 둔다.
  1. `text`: 원래 글 (unicode61, 영어·숫자용)
  2. `text_ko`: 한국어 형태소 분석기(kiwipiepy)로 명사·어근만 뽑아 띄어 쓴 글. 검색어도 같은 방식으로 바꿔서 찾는다.
- kiwipiepy를 이 맥(Intel, Python 3.14)에 설치할 수 없으면, 한국어 2글자 단위로 쪼갠 색인(bigram)으로 대체한다 (§11 스파이크).
- 순위는 BM25. 제목·요약·태그 칸에 가중치를 더 준다.

### 6.4 의미 검색과 임베딩 (v0.2, 결정 D1)

- **Claude 구독에는 임베딩 기능이 없다** (Anthropic은 임베딩 모델을 제공하지 않는다). 의미 검색에 필요한 벡터는 내 컴퓨터에서 만들어야 한다.
- 후보: `bge-m3` (다국어, 한국어 양호, 1024차원, 긴 글 가능)를 Ollama로 실행. 가벼운 대안은 `multilingual-e5-small`(384차원)이다.
- 이 맥은 Intel이라 최신 PyTorch 설치가 어렵다. 그래서 Python에서 직접 모델을 돌리기보다 **Ollama 같은 별도 프로그램을 HTTP로 호출**하는 방식을 기본으로 한다 (§11 스파이크).
- 임베딩이 없을 때(v0.1)는 `parse_query`가 만든 바꿔 쓴 검색어·동의어로 단어 검색을 여러 번 해서 보완한다.
- 임베딩 모델을 바꾸면 전체를 다시 계산해야 한다. 그래서 `chunk_vectors`에 모델 이름을 같이 기록한다.

### 6.5 검색 순서
1. 짧은 단어 검색(공백 기준 2단어 이하이고 질문 표현이 없음)은 AI 없이 바로 단어 검색만 한다. 구독 사용량을 아끼기 위해서다.
2. 문장 질문은 `parse_query`로 조건(기간·종류·카테고리)과 검색어를 뽑는다.
3. 단어 검색 상위 50개와 의미 검색 상위 50개(v0.2)를 RRF(k=60)로 합친다. 조건으로 거른다.
4. 자료 단위로 묶어 상위 20개 카드를 보여준다.
5. 의도가 `answer`면 상위 조각 8개로 `answer`를 호출해 답변을 위에 띄운다. 답변이 가리키는 `chunk_id`가 실제로 넘긴 조각 안에 있는지 검사하고, 아니면 그 출처 번호를 지운다.
6. 답변은 카드 목록이 먼저 뜬 뒤 나중에 채워진다 (기다리게 하지 않음).

### 6.6 가져오기 형식
| 형식 | 처리 |
|---|---|
| 카카오톡 대화 내보내기(.txt, PC·모바일) | 날짜 줄과 메시지 줄을 해석해 메시지 하나를 저장 후보 하나로 만든다. 링크가 있으면 링크 자료, 없으면 메모 자료. 날짜를 저장 시각으로 쓴다. **실제 내보내기 파일 샘플이 필요하다** |
| 브라우저 북마크(.html, Netscape 형식) | 폴더 이름을 힌트 태그로 넣고, 추가한 날짜를 저장 시각으로 쓴다 |
| 메모 파일(.txt, .md 여러 개) | 파일 하나를 메모 자료 하나로. 파일 수정 시각을 저장 시각으로 쓴다 |
| 공통 | 저장 전에 미리보기(개수, 중복, 오류 줄)를 보여주고 확인을 받는다. 같은 파일을 다시 가져와도 중복이 생기지 않는다 |

## 7. 기능 요구사항

형식: ID · 내용 · 버전 · 확인 방법.

### 7.1 저장
| ID | 요구사항 | 버전 | 확인 방법 |
|---|---|---|---|
| FR-C1 | 입력칸에 URL을 넣으면 link 자료를 만들고 1초 안에 응답한다 | 0.1 | API 테스트: 응답 시간 < 1초, 상태 received |
| FR-C2 | URL이 아닌 글은 note 자료로 저장한다. 글 속에 URL이 하나뿐이고 나머지가 짧으면 link로 저장하고 나머지는 메모로 붙인다 | 0.1 | 단위 테스트(분류 규칙) |
| FR-C3 | 파일 끌어다 놓기: txt·md·pdf(0.1), 이미지·docx(0.2). 최대 50MB, 그 외 형식은 이유와 함께 거절 | 0.1/0.2 | API 테스트 |
| FR-C4 | 같은 정규화 URL(추적 파라미터 제거, 끝 `/` 통일)이면 새 자료를 만들지 않고 capture만 추가하고 "이미 있음"으로 응답 | 0.1 | 단위 테스트 |
| FR-C5 | 본문 해시가 같거나 아주 비슷하면(v0.2: 벡터 유사도 0.95 이상) 중복 후보로 표시 | 0.2 | 단위 테스트 |
| FR-C6 | 가져오기(§6.6): 미리보기 → 확인 → 낮은 우선순위로 처리, 진행률 표시 | 0.2 | 샘플 파일 테스트 |
| FR-C7 | 클립보드 이미지 붙여넣기 저장 | 0.2 | 화면 확인 |
| FR-C8 | 브라우저 확장: 현재 페이지 URL·제목·선택 글·화면 HTML 전송 | 0.3 | 수동 확인 |
| FR-C9 | 폰 저장: PWA Web Share Target(안드로이드), iOS 단축어용 저장 API | 0.3 | 실기기 확인 |
| FR-C10 | 유튜브 링크는 yt-dlp로 자막을 받아 본문으로 쓴다 | 0.3 | 통합 테스트 |

### 7.2 처리·AI 정리
| ID | 요구사항 | 버전 | 확인 방법 |
|---|---|---|---|
| FR-P1 | 링크는 페이지를 받아 본문을 추출하고 HTML 사본을 보관한다. 실패하면 "본문을 직접 붙여넣기"를 안내 | 0.1 | 고정 HTML 테스트 |
| FR-P2 | `enrich` 결과를 새 enrichment 버전으로 저장. 사용자가 고친 칸(field_overrides)은 덮어쓰지 않음 | 0.1 | FakeLLM 단위 테스트 |
| FR-P3 | 카테고리는 기존 목록에서 고른다. `is_new`일 때만 새로 만들고 "AI가 만든 카테고리" 표시 | 0.1 | 단위 테스트 |
| FR-P4 | 태그 정규화와 기존 태그 우선. 비슷한 태그(편집 거리·같은 어근)는 기존 태그로 합침 | 0.1 | 단위 테스트 |
| FR-P5 | 외국어 자료도 요약은 한국어. 원문 언어는 `lang`에 기록 | 0.1 | FakeLLM 테스트 + 실제 영어 기사 수동 확인 |
| FR-P6 | 작업 큐: 우선순위·재시도·쉬기·일시정지·재개 | 0.1 | 단위 테스트(고정 시계) |
| FR-P7 | 한도 초과 시 큐 전체를 쉬고, 화면에 "AI 쉬는 중(다시 시작 예정 시각)" 표시 | 0.1 | FakeLLM이 rate_limit 반환하는 테스트 |
| FR-P8 | 사용자가 고친 태그·카테고리 최근 20건을 분류 입력에 예시로 넣음 | 0.2 | 단위 테스트(프롬프트 조립) |
| FR-P9 | 관련 자료: 같은 태그·카테고리 + 벡터 유사도로 상위 5개 | 0.2 | 단위 테스트 |
| FR-P10 | 정리 제안(`reorganize`): 주 1회 또는 수동 실행. 제안은 승인해야 반영 | 0.3 | 단위 테스트 |
| FR-P11 | 다시 처리: 자료 하나 또는 조건에 맞는 자료 전체를 다시 AI 정리 | 0.1 | API 테스트 |

### 7.3 검색
| ID | 요구사항 | 버전 | 확인 방법 |
|---|---|---|---|
| FR-S1 | 입력칸 하나에서 저장과 검색을 구분한다. 링크·긴 글(200자 이상)·파일은 저장, 그 외는 검색. 애매하면 버튼 둘을 보여줌 | 0.1 | 단위 테스트 |
| FR-S2 | 한국어 2글자 검색어("사례")와 조사가 붙은 본문("사례를")이 서로 찾아진다 | 0.1 | 단위 테스트 |
| FR-S3 | 짧은 단어 검색은 AI를 부르지 않는다 | 0.1 | FakeLLM 호출 횟수 0 확인 |
| FR-S4 | 문장 질문은 `parse_query`로 기간·종류·카테고리 조건을 적용 ("지난달" → 지난달 1일~말일) | 0.1 | 고정 시계 + FakeLLM 테스트 |
| FR-S5 | 답변의 출처 번호는 실제 조각만 가리키고, 누르면 원문의 해당 위치로 이동해 강조 | 0.1 | 단위 테스트 + 화면 확인 |
| FR-S6 | 필터: 카테고리·태그·기간·종류·사이트·메모 있음 | 0.1 | API 테스트 |
| FR-S7 | 의미 검색 + RRF 합치기 | 0.2 | 평가 세트(§10) 점수 비교 |
| FR-S8 | 이어서 묻기(이전 검색 조건 유지) | 0.2 | 화면 확인 |
| FR-S9 | 검색 결과 카드는 요약, 태그, 저장일, 원문 보기, 원래 링크를 보여줌 | 0.1 | 화면 확인 |

### 7.4 읽기·메모·편집
| ID | 요구사항 | 버전 | 확인 방법 |
|---|---|---|---|
| FR-E1 | 읽기 화면: 추출 본문, 보관 사본 열기, 원래 링크 | 0.1 | 화면 확인 |
| FR-E2 | 메모(마크다운) 작성·수정. 메모 내용도 검색됨 | 0.1 | API 테스트 |
| FR-E3 | 제목·요약·태그·카테고리 직접 수정 → field_overrides + history 기록 | 0.1 | 단위 테스트 |
| FR-E4 | 모든 변경의 이력 보기와 특정 시점으로 되돌리기 | 0.1 | 단위 테스트 |
| FR-E5 | 삭제는 휴지통으로, 30일 뒤 영구 삭제. 휴지통 자료는 검색에서 빠짐 | 0.1 | 고정 시계 테스트 |
| FR-E6 | 하이라이트(본문 범위 + 메모) | 0.2 | 화면 확인 |
| FR-E7 | AI 다듬기 요청: 바뀌는 부분 미리보기 → 승인 시 반영 | 0.2 | FakeLLM 테스트 |

### 7.5 문서
| ID | 요구사항 | 버전 | 확인 방법 |
|---|---|---|---|
| FR-D1 | 마크다운 문서 만들기·고치기·버전 저장. 문서도 검색됨 | 0.1 | API 테스트 |
| FR-D2 | 선택한 자료나 검색 결과로 `write_doc` 실행 → 출처 번호가 달린 새 문서 | 0.2 | FakeLLM 테스트 |
| FR-D3 | 문서 일부 선택 후 AI에게 수정 요청 → 미리보기 → 반영 | 0.2 | FakeLLM 테스트 |
| FR-D4 | 요청 문구 템플릿 저장·재사용 | 0.3 | 화면 확인 |

### 7.6 보기·관리
| ID | 요구사항 | 버전 | 확인 방법 |
|---|---|---|---|
| FR-V1 | 최근 저장 목록(처리 상태 표시), 카테고리 트리(개수), 태그 목록 | 0.1 | 화면 확인 |
| FR-V2 | 자동 모음(저장된 검색 조건) | 0.2 | API 테스트 |
| FR-V3 | 다시 보기·주간 정리 | 0.3 | 화면 확인 |
| FR-M1 | AI 사용량 화면: 오늘·이번 주 호출 수, 작업별 평균 시간, 대기 작업, 쉬는 중 여부 | 0.1 | 화면 확인 |
| FR-M2 | 처리 속도 설정(시간당 최대 AI 호출 수), 일시정지·재개 | 0.1 | 단위 테스트 |
| FR-M3 | 매일 자동 백업(SQLite 온라인 백업 + archive 폴더), 최근 14개 보관, 복원 명령 | 0.1 | 백업→복원 테스트 |
| FR-M4 | 마크다운 폴더로 내보내기: 자료 하나 = md 파일 하나(앞부분에 태그·카테고리·원래 링크), 옵시디언에서 열림 | 0.2 | 내보내기 결과 테스트 |
| FR-M5 | 설정: 작업별 모델, 요약 길이, 카테고리 목록 편집 | 0.1 | API 테스트 |

## 8. 외부 인터페이스 (HTTP API 초안)

| 메서드·경로 | 용도 |
|---|---|
| `POST /api/captures` | 글·URL 저장 (JSON) |
| `POST /api/captures/files` | 파일 저장 (multipart) |
| `POST /api/imports/preview`, `POST /api/imports/{id}/commit` | 가져오기 미리보기·확정 |
| `GET /api/items`, `GET /api/items/{id}` | 목록(필터·정렬·페이지), 상세 |
| `PATCH /api/items/{id}` | 제목·요약·태그·카테고리 수정 |
| `PUT /api/items/{id}/note` | 메모 |
| `POST /api/items/{id}/reprocess` | 다시 처리 |
| `DELETE /api/items/{id}`, `POST /api/items/{id}/restore` | 휴지통 |
| `GET /api/items/{id}/history`, `POST /api/history/{id}/revert` | 이력·되돌리기 |
| `GET /api/search?q=` | 검색(카드 목록 즉시) |
| `POST /api/search/answer` | 출처 답변(나중에 채움) |
| `GET/POST/PUT /api/documents...` | 문서 |
| `GET /api/categories`, `GET /api/tags` | 분류 목록 |
| `GET /api/status` | 작업 큐·AI 사용량·쉬는 중 여부 |
| `GET /archive/{item_id}` | 보관 사본 보기 (스크립트 제거, 격리 표시) |

화면은 같은 서버가 HTML 조각으로 돌려준다 (HTMX). API는 확장 프로그램·단축어용으로도 쓴다.

## 9. 비기능 요구사항

| ID | 분류 | 요구사항 |
|---|---|---|
| NFR-1 | 성능 | 저장 응답 1초 이내. 단어 검색 응답 0.5초 이내(자료 1만 개 기준). 출처 답변은 카드 먼저, 답변은 15초 안에 |
| NFR-2 | 처리량 | 한도에 걸리지 않으면 링크 하나 처리(받기~AI 정리~색인) 1분 이내 |
| NFR-3 | 보안 | 기본은 127.0.0.1에만 열림. 폰 접속(v0.3)은 Tailscale 주소에서만 받고 접속 토큰 필요 |
| NFR-4 | 보안 | 보관 사본은 스크립트를 제거하고 별도 경로·CSP로 보여줘서 저장한 페이지가 모아 화면을 조작하지 못하게 함 |
| NFR-5 | 보안 | 페이지 받기는 http/https만, 응답 크기 20MB·시간 20초 제한. 가져오기 파일의 내부망 주소(localhost, 사설 IP)는 받지 않음 |
| NFR-6 | 보안 | 저장한 자료 내용은 AI에게 "자료"로만 전달하고 지시로 따르지 않게 시스템 지시에 명시. AI 호출에는 도구가 없으므로 자료 속 지시가 컴퓨터를 조작할 수 없음 |
| NFR-7 | 개인정보 | AI 처리 시 본문이 Anthropic으로 전송됨을 설정 화면에 명시. 자료별 "AI 처리 안 함" 선택 가능 |
| NFR-8 | 신뢰성 | 원문 불변, SQLite WAL, 작업은 재시작해도 이어짐(서버가 꺼졌다 켜져도 큐 유지) |
| NFR-9 | 이식성 | 데이터 폴더 하나 복사로 다른 맥에서 실행. 경로는 모두 데이터 폴더 기준 상대 경로 |
| NFR-10 | 유지보수 | 핵심 로직 테스트 커버리지 80% 이상. AI 호출은 어댑터 한 곳에만 |
| NFR-11 | 관측 | 작업·AI 호출 로그를 DB와 파일에 남김. 오류 화면에서 원인 문구 확인 가능 |

## 10. 테스트 전략

- **TDD**: 유스케이스와 규칙(입력 판별, URL 정규화, 중복, 태그 합치기, 기간 해석, 큐 재시도)은 테스트를 먼저 쓴다.
- **가짜 어댑터**: 단위 테스트에서는 `FakeLLM`, 고정 HTML, 고정 시계를 쓴다. 실제 `claude -p`는 부르지 않는다.
- **AI 호출기 계약 테스트**: 실제 `claude -p`를 1회 부르는 테스트를 따로 두고 수동 실행한다 (구독 사용량 소모).
- **가져오기 골든 파일**: 카톡·북마크 샘플 파일 → 기대 결과 JSON 비교.
- **검색 평가 세트**: 실제 자료 100개 이상 쌓인 뒤 "찾기 시험 문제" 30개(질문 + 정답 자료)를 만들고, 상위 5개 안에 정답이 있는 비율을 잰다. 단어 검색만, 단어+임베딩을 비교해 D1을 결정한다.

## 11. 확인된 사실과 스파이크(먼저 확인할 것)

### 확인됨 (2026-11-20)
- 이 맥의 Claude Code 2.1.328, 로그인 방식 `claude.ai` (구독). `ANTHROPIC_API_KEY` 없음.
- §6.2 옵션으로 Haiku 구조화 출력 호출 성공. 약 3초, 입력 약 1.2k 토큰, 출력 148 토큰.
- `--bare` 모드는 구독 로그인을 쓰지 않는다(공식 문서). 그래서 쓰지 않는다.
- Anthropic 문서: 다른 사람에게 claude.ai 로그인을 제공하는 제품은 승인 없이는 불가. 모아는 1인용이므로 해당 없음. 공유하려면 API 키로 전환.

### 스파이크 (v0.1 개발 첫 단계에서 확인)
| # | 확인할 것 | 실패 시 대안 |
|---|---|---|
| SP-1 | 구독 한도 초과 시 `claude -p`의 출력 형태(오류 문구, 다시 쓸 수 있는 시각 포함 여부) | 오류 문구 패턴 + 고정 대기(30분) |
| SP-2 | kiwipiepy가 Intel 맥 + Python 3.14(또는 3.12)에 설치되는지 | 한국어 bigram 색인 |
| SP-3 | trafilatura로 한국 언론사·블로그(네이버 블로그 iframe 등) 본문 추출 품질 | 사이트별 규칙, 직접 붙여넣기 안내 |
| SP-4 | 이미지 자료: `claude -p`에 이미지 파일 읽기만 허용(`--tools Read`, 전용 폴더)해서 글자 읽기가 되는지 | macOS 내장 글자 인식(Vision) |
| SP-5 | Ollama가 이 Intel 맥에서 돌고 bge-m3 임베딩 속도가 쓸 만한지 (조각 1,000개 기준) | 더 작은 모델, 또는 임베딩 없이 운영 |
| SP-6 | 카카오톡 내보내기 txt 실제 형식 (PC/모바일) | 사용자에게 샘플 요청 |

## 12. 바뀐 내용

| 버전 | 날짜 | 내용 |
|---|---|---|
| v0.1 | 2026-11-20 | 첫 초안 |
