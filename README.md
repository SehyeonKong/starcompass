# Starcompass (스타컴퍼스)

던져 넣기만 하면 AI가 요약·분류·정리하고, 말로 물어보면 원문과 함께 찾아주는 1인용 자료 보관함.
내 컴퓨터에서 실행하고, AI는 Claude 구독(Claude Code `claude -p`)으로만 쓴다.

- 기획: [docs/PRD.md](docs/PRD.md)
- 요구사항: [docs/SRS.md](docs/SRS.md)

상태: 기획 단계 (코드 없음) — PRD v0.7.4 · SRS v0.8.4 (2026-11-24 3D 구조 화면 결정: 별·태양계 골라 쓰기, 시안은 `prototypes/3d/`)

## 프로토타입 실행 (브랜치 `proto/core-loop`)

핵심 한 바퀴(넣기 → 분류 → 찾기 → 3D)를 맥에서 바로 돌려 보는 시험판. 분류·요약은 **낱말 규칙 흉내**(Claude 안 씀, 사용량 0).

```sh
python3 -m venv .venv && .venv/bin/pip install fastapi uvicorn jinja2 python-multipart pypdf pytest httpx
.venv/bin/python -m starcompass --seed     # http://127.0.0.1:8765 , 예시 자료 73개
.venv/bin/python -m pytest -q              # 시험
```

- 입력칸: **Enter** = 링크·200자 이상은 저장, 짧으면 검색 / **⌘Enter** = 메모로 저장 / 파일은 화면에 끌어다 놓기(⌥ = 비공개)
- 데이터는 저장소 안 `.proto-data/`(지워도 됨). 다른 곳: `--data 폴더` 또는 `STARCOMPASS_DATA_DIR`
- 들어 있는 것: 링크(웹페이지 받아 제목·본문, 내부 주소는 안 감)·메모·파일(txt·md·csv·html·pdf 글 꺼내기, 그 밖은 원본만), 낱말 분류·확인 필요·옮기기, FTS5 검색(3글자 미만은 LIKE)·비슷한 분류 함께, 자료 상세(원본 열기·메모·제목 고치기·삭제), 3D(별/태양계·화려하게, 설정 기억, 점 누르면 자료로)
- 탭: 넣기 · 찾기 · 지도(별/태양계) · 달력 · 확인(D-day 기한·제안·분류). 스크린샷은 맥 내장 글자 인식으로 읽고 기한을 찾아 제안, 호서대 LMS 달력 주소는 ⚙에서 1주일마다 가져옴
- 빠진 것(실제 서비스에서): Claude 분류·요약·말로 찾기, 도커·맥 도우미, 한글·워드·PPT·엑셀, 되돌리기, 백업, 늘 켜 두기, 음악·비서, iCloud 달력
