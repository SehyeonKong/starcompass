# Starcompass (스타컴퍼스)

던져 넣기만 하면 AI가 요약·분류·정리하고, 말로 물어보면 원문과 함께 찾아주는 1인용 자료 보관함.
내 컴퓨터에서 실행하고, AI는 Claude 구독(Claude Code `claude -p`)으로만 쓴다.

- 기획: [docs/PRD.md](docs/PRD.md)
- 요구사항: [docs/SRS.md](docs/SRS.md)

상태: **동작 프로토타입이 `main`에 있음** (2026-11-30). v0.1 계획 문서 전. 3D 화면 시안은 `prototypes/3d/`.

## 실행

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # Python 3.14에서 확인
.venv/bin/python -m starcompass --seed     # http://127.0.0.1:8765 , 비어 있으면 예시 자료
.venv/bin/python -m pytest -q              # 시험
```

- 데이터는 저장소 안 `.proto-data/`(지워도 됨). 다른 곳: `--data 폴더` 또는 `STARCOMPASS_DATA_DIR`
- 서버 끄기: `pkill -f "\-m starcompass"`. CSS·JS를 고친 뒤엔 서버를 다시 켜야 브라우저가 새 파일을 받음
- `127.0.0.1`·`localhost` 이름으로만 열림. 다른 이름(폰에서 tailscale 등)은 `STARCOMPASS_ALLOWED_HOSTS=이름1,이름2`

## 들어 있는 것

| 탭·기능 | 내용 | 진짜 / 흉내 |
|---|---|---|
| 넣기 | 링크(웹페이지 받기, 내부 주소는 안 감)·메모·파일(txt·md·csv·html·pdf 글 꺼내기, 사진은 맥 글자 인식), ⌥ 드롭 = 비공개 | 진짜 |
| 분류·요약 | 낱말 규칙으로 대분류›소분류, 확신 낮으면 확인 탭 | **흉내**(나중에 Claude로, `Enricher` 포트) |
| 검색 | FTS5 trigram(2글자 이하는 LIKE), 분류 안에서만 찾기, '이번 주 과제' 같은 날짜 말 | 진짜 |
| 묻기 | 부탁 말 → 구독 Claude가 내 자료·일정을 근거로 답(도구 없음, 비공개 제외), 자료 하나 정리·묻기 | 진짜 |
| 지도 | three.js 별/태양계, 목록으로 보기 | 진짜 |
| 달력·확인 | 자료·스크린샷에서 기한 찾기 → 승인하면 달력, D-day, 호서대 LMS 주 1회(주소는 키체인), 아이폰 달력 읽기·'스타컴퍼스' 달력에 쓰기(Swift 도우미 앱) | 진짜 |
| 비서 | 마감 알림(맥 알림 센터), 아침 브리핑·주간 회고, D-3 준비 계획, ⌘J 비서 창 | 진짜 |
| 받은 폴더 | iCloud Drive/스타컴퍼스/받은 폴더 → 자동으로 넣음, 안의 `비공개/`는 비공개로 | 진짜 |
| 인스타 | gallery-dl + 크롬 로그인 쿠키로 설명글·사진 | 진짜(실제 링크 시험 남음) |

빠진 것: Claude 분류·요약(지금은 흉내), 한글·워드·PPT·엑셀 글 꺼내기, 되돌리기, 백업, 늘 켜 두기(launchd), 음악·곡 카드, 폰 접속.
