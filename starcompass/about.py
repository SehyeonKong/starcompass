"""분류 소개 카드(12/03 사용자: 개발 프로젝트를 열면 무엇인지·어느 단계·다음에 뭘 할지).

소개는 사람이 고치기 쉬운 글 한 칸. 줄 머리로 나눔:
  아무 줄          → 소개 문단
  '단계: …'        → 진행 단계
  '다음: …', '- …' → 다음 할 일(여러 줄)
  '폴더: ~/dev/…'  → 작업 폴더 → 'Claude Code로 이어 하기' 명령을 같이 보여 줌
  '기준: …'        → 언제 기준으로 적은 글인지
"""
from __future__ import annotations

import re
import shlex

MAX_ABOUT = 1500
CC_PROMPT = "이 프로젝트 다음 할 일부터 이어서 해 줘"
_KEY = re.compile(r"^(단계|다음|폴더|기준)\s*[:：]\s*(.*)$")


def clean_about(text: str | None) -> str:
    lines = [ln.rstrip() for ln in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out = "\n".join(lines).strip()
    out = re.sub(r"\n{3,}", "\n\n", out)
    if len(out) > MAX_ABOUT:
        raise ValueError(f"소개는 {MAX_ABOUT}자까지예요")
    return out


def about_card(text: str | None) -> dict | None:
    """소개 글 → 화면용 카드. 빈 글이면 None."""
    text = (text or "").strip()
    if not text:
        return None
    intro: list[str] = []
    nxt: list[str] = []
    stage = folder = asof = ""
    para: list[str] = []

    def flush():
        if para:
            intro.append(" ".join(para))
            para.clear()

    for raw in text.split("\n"):
        ln = raw.strip()
        if not ln:
            flush()
            continue
        m = _KEY.match(ln)
        if m:
            flush()
            k, v = m.group(1), m.group(2).strip()
            if k == "단계":
                stage = v
            elif k == "다음":
                if v:
                    nxt.append(v)
            elif k == "폴더":
                folder = v
            else:
                asof = v
        elif ln.startswith(("- ", "· ", "• ")):
            flush()
            nxt.append(ln[2:].strip())
        else:
            para.append(ln)
    flush()
    cc = ""
    if folder:
        # ~는 셸이 풀어야 해서 따옴표 밖에 둠(나머지 경로만 감쌈)
        path = folder if re.fullmatch(r"[~\w./-]+", folder) else shlex.quote(folder)
        cc = f'cd {path} && claude "{CC_PROMPT}"'
    return dict(intro=intro, stage=stage, next=nxt, folder=folder, asof=asof, cc=cc)
