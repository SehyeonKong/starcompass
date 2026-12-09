# Starcompass (스타컴퍼스)

던져 넣기만 하면 AI가 요약·분류·정리하고, 말로 물어보면 원문과 함께 찾아주는 1인용 자료 보관함.
내 컴퓨터에서 실행하고, AI는 Claude 구독(Claude Code `claude -p`)으로만 쓴다.

> 2026-2학기 「생성형 AI와 서비스 개발」 기말 프로젝트 · FastAPI + Jinja + HTMX + three.js, SQLite FTS5 · 시험 451개(pytest)

![3D 태양계 지도 — 대분류는 행성, 소분류는 위성, 자료 하나는 작은 빛](docs/screenshots/map.jpg)

- 기획: [docs/PRD.md](docs/PRD.md) — v0.1 실제 모습은 §0
- 요구사항: [docs/SRS.md](docs/SRS.md) — v0.1 구현 상태는 §7.0
- 구현 계획: [docs/PLAN.md](docs/PLAN.md) (v0.1 = M0~M5, D01~D44)
- 성공 기준 점검표: [docs/REGRESSION.md](docs/REGRESSION.md)
- 설치 뒤 할 것(Claude Code 금지 규칙·비밀값·되살리기): [docs/setup.md](docs/setup.md), 단축어·Finder 우클릭 넣기: [docs/shortcut.md](docs/shortcut.md)

상태(2026-12-04): **`v0.1.0`** — M0~M5 끝(단축어·인스타·3D 지도는 실제로 쓰며 확인, 시리로 저장은 안 씀), 12/03~04엔 실제로 쓰면서 나온 의견을 반영(PRD §0). 지금은 한 달 써 보기. 3D 화면 시안은 `prototypes/3d/`.

## 실행

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # Python 3.14에서 확인(3.12 이상)
.venv/bin/python -m starcompass doctor            # 켤 수 있는지 점검(SQLite·Python·Claude Code·데이터 폴더·launchd)
.venv/bin/python -m starcompass --seed            # http://127.0.0.1:8765 , 비어 있으면 예시 자료
.venv/bin/python -m pytest -q                     # 시험
```

### 데이터 폴더
- 기본 `~/StarcompassData`(다른 곳: `--data 폴더` 또는 `STARCOMPASS_DATA_DIR`). 이 폴더 하나만 복사하면 다른 맥으로 옮겨져요(원본 파일 경로는 폴더 기준).
- iCloud Drive·바탕화면·문서 안이면 켜지지 않아요(iCloud 동기화가 DB를 깨뜨릴 수 있음).
- 한 폴더에 서버 하나: 이미 켜져 있으면 두 번째는 "이미 켜져 있어요(pid)"로 멈춰요.
- 프로토타입 때 폴더(저장소 안 `.proto-data`)에서 옮기기: 서버를 끄고 `.venv/bin/python -m starcompass migrate-data` (복사 → 자료 수·파일 수·크기 검사, 옛 폴더는 그대로 남김).

### 늘 켜 두기 (launchd)
```sh
.venv/bin/python -m starcompass service install     # 로그인하면 켜지고, 멈추면 다시 켜짐
.venv/bin/python -m starcompass service status
.venv/bin/python -m starcompass service uninstall
.venv/bin/python -m starcompass service probe       # launchd 안에서 iCloud·키체인·달력·글자 인식이 되는지(SP-16)
```
- 로그: `~/StarcompassData/logs/starcompass.log`(2MB씩 돌려 씀, 지난 것 4개), 죽을 때 남는 글은 `launchd.log`.
- 손으로 켠 서버 끄기: `pkill -f "\-m starcompass"`. launchd로 켰으면 `service uninstall`(안 그러면 다시 켜짐).
- CSS·JS를 고친 뒤엔 서버를 다시 켜야 브라우저가 새 파일을 받음.

### 그 밖
- `127.0.0.1`·`localhost` 이름으로만 열림. 다른 이름(폰에서 tailscale 등)은 `STARCOMPASS_ALLOWED_HOSTS=이름1,이름2`
- 폰: `tailscale serve`로 사설망 HTTPS를 연 뒤 `service install --allow-host 맥이름.….ts.net`. 사파리에서 열고 '홈 화면에 추가'
- `STARCOMPASS_BACKGROUND=0`: 받은 폴더·LMS·달력·비서·글자 인식을 끈 시험용 서버(데이터 복사본으로 화면만 볼 때)
- 바꾼 기록과 되돌리기: `GET /api/ops`, `POST /api/ops/{id}/revert` (제목·분류·메모·분류 만들기/지우기·일정·제안 승인)
- 백업 되살리기(빈 폴더로): `.venv/bin/python -m starcompass restore <backups/날짜 폴더 또는 iCloud .dmg> --to 빈폴더` (자세히는 `docs/setup.md`)
- 측정 도구: `tools/regression_probe.py`(성공 기준 전체, 약 4분, 임시 폴더), `tools/search_eval.py`(검색 평가)
- 그 밖 도구: `tools/finder_quick_action.py install`(Finder 우클릭 '스타컴퍼스에 넣기'), `tools/project_status.py`(~/dev 프로젝트마다 현황 문서, `docs/setup.md`), `starcompass shorten-summaries --preview 파일`(예전 요약을 한 줄로, 확인 뒤 `--apply`)

## 들어 있는 것 (v0.1)

탭은 검색·넣기·지도·달력·일정·확인(⌘1~6). 맥 첫 화면은 지도(처음 열 때 별 사이를 지나 태양계로 4초 비행), 폰은 검색.

| 탭·기능 | 내용 |
|---|---|
| 검색 | 단어 검색(FTS5 trigram, 2글자 이하 LIKE) 먼저 → 문장이면 뜻으로 찾기(Claude가 풀고 고름) + 출처 답변. 거르기(기간·형식·메모·출처 사이트), 부탁 말이면 묻기. 첫 화면에 대분류와 최근 넣은 것(버튼으로 펼침) |
| 넣기 | 링크(웹페이지·노션 공개 페이지 본문, 내부 주소는 안 감)·메모·파일 아무거나·⌘V 사진, ⌥ 드롭 = 비공개. 같은 링크·같은 파일은 새로 안 만듦. 넣은 글자는 별빛으로 흩어짐. Finder 우클릭으로도 넣음 |
| 글 꺼내기 | PDF(스캔은 맥 글자 인식)·hwp·hwpx·Word·PPT·엑셀·csv·사진·txt·md·html, 모르는 형식은 이름만(원본은 늘 보관) |
| 정리 | 구독 Claude(haiku)가 한 줄 요약(20자 안팎 명사구)·태그·분류·찾을 말·종류·오래된 정보 경고. 확신 낮으면 확인 탭, 같은 주제 3개면 새 소분류 제안. 분류 설명(+ 팝업)을 보고 고름. 5시간 예산·내가 Claude Code 쓰는 중이면 양보·버전 바뀌면 확인 호출 |
| 자료 서랍 | 한 줄 요약 → 메모 → 묻기 → 본문, 원본 열기, 이 자료에 묻기·Claude 정리, 직접 고치기·이력·되돌리기, 휴지통 30일, 새 문서(마크다운) |
| 지도 | three.js 태양계. 궤도 순서 = 분류 순서, 소분류 = 위성. 소분류 서랍 맨 위에 소개 카드(진행 단계·다음 할 일). 새 자료는 날아 들어옴(지도를 다시 만들지 않음), 가만히 1분이면 그리기를 쉼, 목록으로 보기 |
| 달력 | 월 달력·한 줄 추가, 아이폰 달력 읽기·'스타컴퍼스' 달력에 쓰기(Swift 도우미 앱). 직접 쓴 메모 속 기한은 바로 달력 + [되돌리기] |
| 일정 | 마감 D-day(숫자 = 사흘 안), 맨 위에 아침 브리핑·주간 회고 |
| 확인 | 분류 확인·날짜 제안('달력에 넣을까요?')·새 소분류·곡 카드·LMS. 승인 창구 하나·자동 허용(1시간 20건 넘으면 멈춤) |
| 비서 | 마감 알림(맥 알림 센터), 아침 브리핑·주간 회고, D-3 준비 계획, 호서대 LMS 주 1회·제출 확인 |
| 음악 | 음악 작업 폴더 연결(5분마다 훑음, '지금' 단추), 곡 카드 = 음악 › 곡 제목 위성(승인하면 만들어짐) |
| 받은 폴더 | iCloud Drive/스타컴퍼스/받은 폴더 → 1.5~3초 안에 넣음, 안의 `비공개/`는 비공개로. 아이폰 단축어도 여기로 |
| 인스타 | gallery-dl + 크롬 로그인 쿠키로 설명글·사진 |
| ⚙ | Claude 사용량(밖 도구가 부른 것도)·정리 멈추기·작업별 모델, 백업(매일 3시 맥 안 7개 + 암호 건 iCloud 사본 3개, 3일 연속 실패면 알림), 자동 허용 목록, LMS·달력·음악 폴더 설정. 분류 순서·설명·소개는 + 팝업 |
| 폰 | Tailscale 사설망 웹앱, 맥과 똑같이 전부(지도 탭만 숨김) |

v0.2로 미룬 것: 카톡·북마크 가져오기, 뜻으로 찾기 속도·정확도(12/04 실제 자료 23/30·평균 3.3초), 요약 길이 설정, zip·eml, 영상 화면 읽기, Claude Code 연결(MCP) 등 — [PLAN §6](docs/PLAN.md). 12/04 화면 정리 때 뺀 것(사용자 결정): 비서 창(⌘J, 서버 쪽 `/f/chat`만 남음)·태그 모음·목록 '제목으로 거르기'.
