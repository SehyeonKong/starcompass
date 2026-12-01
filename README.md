# Starcompass (스타컴퍼스)

던져 넣기만 하면 AI가 요약·분류·정리하고, 말로 물어보면 원문과 함께 찾아주는 1인용 자료 보관함.
내 컴퓨터에서 실행하고, AI는 Claude 구독(Claude Code `claude -p`)으로만 쓴다.

- 기획: [docs/PRD.md](docs/PRD.md)
- 요구사항: [docs/SRS.md](docs/SRS.md)

- 구현 계획: [docs/PLAN.md](docs/PLAN.md) (v0.1 = M0~M5, D01~D44)

상태: 동작 프로토타입을 키워 v0.1로 만드는 중(결정 D22: 도커 대신 맥에서 바로). M0 바탕(데이터 폴더·이력·launchd·예약 작업). 3D 화면 시안은 `prototypes/3d/`.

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
- `STARCOMPASS_BACKGROUND=0`: 받은 폴더·LMS·달력·비서·글자 인식을 끈 시험용 서버(데이터 복사본으로 화면만 볼 때)
- 바꾼 기록과 되돌리기: `GET /api/ops`, `POST /api/ops/{id}/revert` (제목·분류·메모·분류 만들기/지우기·일정·제안 승인)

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

빠진 것: Claude 분류·요약(지금은 흉내, M1), 한글·워드·PPT·엑셀 글 꺼내기(M2), 휴지통·백업(M4), 음악·곡 카드, 폰 접속.
