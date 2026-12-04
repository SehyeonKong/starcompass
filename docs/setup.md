# 스타컴퍼스 설치·안전 설정

PRD §8.2 '알려진 한계'를 메우는 설정 모음. 맥에서 바로 도는 1인용이라, 같은 맥에서 셸을 쓰는 프로그램(자동 모드의 Claude Code 포함)은 화면을 흉내 내 승인하거나 DB를 직접 고칠 수 있다. 스타컴퍼스 혼자서는 막지 못하므로 아래를 권한다.

## 1. 설치

```sh
cd ~/dev/starcompass/starcompass
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m starcompass doctor            # SQLite·Python·Claude Code·데이터 폴더 점검
.venv/bin/python -m starcompass service install   # 로그인하면 켜지고 멈추면 다시 켜짐(launchd)
```

- 데이터 폴더 `~/StarcompassData`(권한 0700). iCloud Drive·바탕화면·문서 안이면 켜지지 않는다.
- 서버는 127.0.0.1에만, 정해 둔 이름(127.0.0.1·localhost)으로 온 요청만 받는다. 다른 사이트에서 온 POST는 거절.

## 2. Claude Code 금지 규칙 (권장, 사용자가 승인해 적용)

`~/.claude/settings.json`의 `permissions.deny`에 넣는다. **적용 전에 Claude Code의 `/permissions` 화면이나 공식 문서로 문법을 한 번 확인한다**(버전에 따라 바뀔 수 있음). 글자 패턴이라 `python -c` 같은 다른 우회는 못 막는 보조 수단이다.

### 기본(권장): 고치기만 막기 — 스타컴퍼스를 계속 개발하는 맥 · **12/02 이 맥북에 적용함(사용자 승인)**
```json
{
  "permissions": {
    "deny": [
      "Edit(~/StarcompassData/**)",
      "Bash(sqlite3 ~/StarcompassData*)",
      "Bash(sqlite3 /Users/<사용자>/StarcompassData*)",
      "Bash(rm -rf ~/StarcompassData*)",
      "Bash(rm -rf /Users/<사용자>/StarcompassData*)"
    ]
  }
}
```
- `Edit(경로)` 하나가 Write·Edit 등 파일 쓰기 도구를 모두 막는다(`Write(경로)` 규칙은 파일 권한 검사에 쓰이지 않음). Bash 규칙은 명령 앞부분 맞추기(`명령*`)라 `~`와 전체 경로 둘 다 적는다.
- 적용 뒤 확인: Claude Code로 `~/StarcompassData/`에 파일을 쓰게 하면 "denied by your permission settings"로 막힘(12/02 확인).

### 엄격: 읽기도 막기 — 개발을 마친 뒤
```json
{
  "permissions": {
    "deny": [
      "Read(~/StarcompassData/**)",
      "Edit(~/StarcompassData/**)",
      "Bash(sqlite3 *)",
      "WebFetch(domain:127.0.0.1)",
      "WebFetch(domain:localhost)"
    ]
  }
}
```

- 승인·자동 허용 주소(`/proposals/…/ok`, `/api/auto-allow/…`, `/api/ops/…/revert`)를 `curl`로 부르는 것은 Bash 패턴으로 다 막기 어렵다. 더 강하게 막아야 하면 승인할 때 Touch ID를 누르게 하는 방식(브라우저 패스키, 반나절~1일)을 나중에 붙인다(PRD D15).

## 3. 비밀값이 있는 곳

| 무엇 | 어디 | 비고 |
|---|---|---|
| 호서대 LMS 달력 주소(토큰 포함) | 맥 키체인 `starcompass` / `lms_ical_url` | DB에서 옮김(11/30) |
| 백업 암호 | 맥 키체인 `starcompass` / `backup_password` | 처음 한 번 화면에 보여 줌 → **아이폰 '암호' 앱 등에 따로 적어 두기**. 없으면 iCloud 사본을 못 연다 |
| 인스타 로그인 | 크롬 쿠키(스타컴퍼스는 읽기만) | gallery-dl |
| Claude 구독 로그인 | Claude Code 자체(키체인) | 스타컴퍼스는 `claude -p`만 부름, API 키 안 씀 |

- DB·로그·백업 파일 이름에는 비밀값을 넣지 않는다. 로그에는 검색어·자료 내용·받은 폴더 파일 이름을 남기지 않는다(NFR-28, 12/02 점검).
- Claude로 가는 모든 글은 `outbound.py`를 지난다: 키·토큰·비밀번호 모양은 `[가린 비밀값]`, 비공개 자료가 섞이면 보내지 않음.

## 4. 백업과 되살리기

- 매일 3시(맥이 자고 있었으면 깨어난 뒤): 맥 안 `~/StarcompassData/backups/`(최근 7개) + (켰으면) iCloud Drive `스타컴퍼스 백업/`에 암호 건 이미지(최근 3개).
- 되살리기(빈 폴더로):
  ```sh
  .venv/bin/python -m starcompass restore ~/StarcompassData/backups/20261202-030000 --to ~/StarcompassRestore
  .venv/bin/python -m starcompass restore "~/Library/Mobile Documents/com~apple~CloudDocs/스타컴퍼스 백업/Starcompass-….dmg" --to ~/StarcompassRestore
  ```
  되살린 폴더로 켜 보고 맞으면 `service uninstall` → 폴더 바꾸기 → `service install`.
- 한 달에 한 번 iCloud 사본으로 되살려 보기를 권한다.

## 5. 점검 결과 (2026-12-02, M4 D38)

| 항목 | 결과 |
|---|---|
| 로그에 검색어·자료 내용 | 없음. 받은 폴더 실패 로그의 파일 이름은 첫 글자+확장자로 가림 |
| 원본 열기 | HTML·SVG·XML 원본은 `Content-Security-Policy: sandbox`, 모든 파일 `nosniff` |
| 접속 이름 | 127.0.0.1·localhost만(DNS 리바인딩 막기), 다른 출처 POST 403 |
| 링크 받기 | 접속하는 순간 주소 검사(내부 주소 안 감), 리다이렉트도 검사 |
| 파일 글 꺼내기 | 따로 떨어진 프로세스(시간 600초·메모리 2GB), 압축 폭탄 검사, 매크로 실행 안 함 |
| Claude 호출 | 도구 없음·빈 폴더·설정 안 읽음·API 키 뺌, 자료는 감싸서(닫는 표시 바꿔 넣기) |
| 자동 허용 | 위험한 일 규칙 거절, 1시간 20건 넘으면 멈춤, 모든 변경은 이력·되돌리기 |

## 프로젝트 현황 문서 (12/04)

`tools/project_status.py` — Claude 메모리의 프로젝트 메모(`project_*.md`)를 Haiku가 '현황·다음 할 일'(2천5백 자 안쪽)로 줄여, 스타컴퍼스의 직접 쓴 문서 하나를 제자리에서 고침(고친 기록·되돌리기 그대로). 메모가 그대로면 건너뜀, 서버가 꺼져 있으면 조용히 건너뜀.

```sh
.venv/bin/python tools/project_status.py list                  # 프로젝트 ↔ 메모 ↔ 자료 번호
.venv/bin/python tools/project_status.py sync 스타컴퍼스 --preview   # 미리보기(안 바꿈, 승인 뒤 같은 글 그대로 씀)
.venv/bin/python tools/project_status.py sync 스타컴퍼스
.venv/bin/python tools/project_status.py add 이름 project_x.md
```
설정·자료 번호: `~/.config/starcompass/project_status.json`. 언제 고칠지는 사용자가 정함(작업 마칠 때 Claude가 물어봄).
