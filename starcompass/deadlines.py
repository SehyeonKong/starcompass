"""자료 글에서 기한·약속 찾기(규칙). 찾은 건 바로 넣지 않고 확인 탭에 제안으로 올림(승인 후 달력에).

실제 서비스에선 같은 자리에 Claude가 더 정확히 찾는다(사진은 글자 인식 뒤).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from .quickdate import parse_quick

DEADLINE = ("마감", "제출", "기한", "까지", "due", "deadline", "만료", "납부", "결제일", "신청", "안에", "이내", "내로", "중으로")
APPOINT = ("약속", "회의", "미팅", "면접", "시험", "발표", "공연", "합주", "리허설", "예약", "진료", "모임", "세미나", "행사", "수업")


@dataclass
class Mention:
    title: str
    day: date
    start: tuple[int, int] | None
    kind: str          # deadline | event
    line: str


def _segments(text: str):
    for line in (text or "").splitlines():
        for seg in re.split(r"(?<=[.!?。])\s+|\s*[;·]\s*", line):
            seg = seg.strip()
            if 3 <= len(seg) <= 200:
                yield seg


def _clean_title(t: str, fallback: str) -> str:
    t = re.sub(r"\s*(은|는|이|가|을|를|에|까지|부터)\s*$", "", t.strip(" ,:-~")).strip(" ,:-~")
    t = re.sub(r"\s{2,}", " ", t)
    if len(t) < 2:
        t = fallback
    return t[:60]


# 남이 쓴 글(웹 글·사진·파일)에서 믿을 날짜: 달·날이 분명히 적힌 것만. '오늘'·'금요일'·'30일'·'2.1'은 쓴 사람 기준이거나
# 날짜가 아닐 때가 많음(12/03 사용자 '디데이 할 것도 아닌데?' — 발표 대본의 '오늘 발표는…', 글의 '최근 30일', 'v2.1'이 D-day로 뜸)
EXPLICIT = ("ymd", "md")


def find_mentions(title: str, text: str, base: date, today: date, explicit_only: bool = False) -> list[Mention]:
    """base = 자료를 넣은 날(‘내일’·‘금요일’의 기준). today 이전은 버림.
    explicit_only = 사용자가 직접 쓴 글이 아님 → 달·날이 적힌 날짜만."""
    out, seen = [], set()
    for seg in _segments((title or "") + "\n" + (text or "")):
        low = seg.lower()
        kind = "deadline" if any(k in low for k in DEADLINE) else "event" if any(k in low for k in APPOINT) else None
        if not kind:
            continue
        q = parse_quick(seg, base)
        if not q.found or q.day < today or (explicit_only and q.via not in EXPLICIT):
            continue
        name = _clean_title(q.title, title or "일정")
        key = (q.day, name)
        if key in seen:
            continue
        seen.add(key)
        out.append(Mention(name, q.day, q.start, kind, seg))
    return out
