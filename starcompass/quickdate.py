"""일정 한 줄 해석: "내일 3시 합주" → 날짜·시간·제목. 규칙 기반(실제 서비스에선 애매하면 Claude에게)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

WEEK = "월화수목금토일"


@dataclass
class Quick:
    title: str
    day: date
    start: tuple[int, int] | None    # (시, 분). None이면 종일
    minutes: int = 60
    found: bool = True               # 글 안에서 날짜를 실제로 찾았는지(못 찾으면 기본 날짜)


def _strip(text: str, m: re.Match) -> str:
    return (text[:m.start()] + " " + text[m.end():]).strip()


def parse_quick(text: str, today: date, default_day: date | None = None) -> Quick:
    t = " ".join((text or "").split())
    day = None

    rel = {"오늘": 0, "금일": 0, "내일": 1, "낼": 1, "모레": 2, "글피": 3}
    m = re.search(r"(?<![가-힣])(오늘|금일|내일|낼|모레|글피)(?![가-힣])", t)
    if m:
        day = today + timedelta(days=rel[m.group(1)]); t = _strip(t, m)

    if day is None:
        m = re.search(r"(이번\s?주|다음\s?주|담주|다다음\s?주)?\s?([월화수목금토일])요일", t)
        if m:
            wd = WEEK.index(m.group(2))
            monday = today - timedelta(days=today.weekday())
            pre = (m.group(1) or "").replace(" ", "")
            if pre in ("다음주", "담주"):
                day = monday + timedelta(days=7 + wd)
            elif pre == "다다음주":
                day = monday + timedelta(days=14 + wd)
            elif pre == "이번주":
                day = monday + timedelta(days=wd)
            else:   # 그냥 "금요일" = 다가오는 그 요일(오늘 포함)
                day = today + timedelta(days=(wd - today.weekday()) % 7)
            t = _strip(t, m)

    if day is None:
        m = re.search(r"(?<!\d)(\d{1,2})\s?월\s?(\d{1,2})\s?일|(?<![\d:])(\d{1,2})[/.](\d{1,2})(?![\d:])", t)
        if m:
            mo, d = (int(m.group(1)), int(m.group(2))) if m.group(1) else (int(m.group(3)), int(m.group(4)))
            try:
                day = date(today.year, mo, d)
                if day < today - timedelta(days=60):
                    day = date(today.year + 1, mo, d)
                t = _strip(t, m)
            except ValueError:
                day = None

    if day is None:
        m = re.search(r"(?<![\d월])(\d{1,2})\s?일(?![가-힣])", t)
        if m and 1 <= int(m.group(1)) <= 31:
            d = int(m.group(1))
            y, mo = today.year, today.month
            if d < today.day:
                mo += 1
                if mo > 12:
                    y, mo = y + 1, 1
            try:
                day = date(y, mo, d); t = _strip(t, m)
            except ValueError:
                day = None

    minutes = 60
    m = re.search(r"(\d{1,2})\s?시간(?:\s?동안)?", t)
    if m:
        minutes = int(m.group(1)) * 60; t = _strip(t, m)

    start = None
    m = re.search(r"(오전|오후|아침|낮|저녁|밤|새벽)?\s?(\d{1,2})\s?시(?:\s?(\d{1,2})\s?분|\s?(반))?(?:에|부터)?", t) \
        or re.search(r"(오전|오후|아침|낮|저녁|밤|새벽)?\s?(\d{1,2}):(\d{2})(?:에|부터)?", t)
    if m:
        mer, h = m.group(1), int(m.group(2))
        mi = int(m.group(3)) if m.lastindex and m.lastindex >= 3 and m.group(3) else 0
        if m.re.pattern.find("반") >= 0 and m.lastindex and m.lastindex >= 4 and m.group(4):
            mi = 30
        if mer in ("오후", "저녁", "밤") and h < 12:
            h += 12
        elif mer in ("오전", "아침", "새벽") and h == 12:
            h = 0
        elif mer is None and 1 <= h <= 7:
            h += 12            # "3시 합주"는 보통 오후
        if 0 <= h <= 23 and 0 <= mi <= 59:
            start = (h, mi); t = _strip(t, m)

    title = re.sub(r"^\s*(에|에서|까지|부터)\s+", "", t).strip(" ,·-") or "일정"
    return Quick(title=title, day=day or default_day or today, start=start, minutes=minutes, found=day is not None)


def to_range(q: Quick) -> tuple[float, float, bool]:
    if q.start is None:
        s = datetime(q.day.year, q.day.month, q.day.day)
        return s.timestamp(), (s + timedelta(days=1)).timestamp(), True
    s = datetime(q.day.year, q.day.month, q.day.day, q.start[0], q.start[1])
    return s.timestamp(), (s + timedelta(minutes=q.minutes)).timestamp(), False
