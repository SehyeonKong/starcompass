"""일정 한 줄 해석: "내일 3시 합주" → 날짜·시간·제목. 규칙 기반(실제 서비스에선 애매하면 Claude에게)."""
from __future__ import annotations

import calendar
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
    via: str = ""                    # 무엇으로 찾았나: rel(오늘·내일) week(요일) period(이번 주 안) ymd(연도까지) md(12월 3일·12/3) dot(12.3) d(3일)


def _strip(text: str, m: re.Match) -> str:
    return (text[:m.start()] + " " + text[m.end():]).strip()


def parse_quick(text: str, today: date, default_day: date | None = None) -> Quick:
    t = " ".join((text or "").split())
    day, via = None, ""

    rel = {"오늘": 0, "금일": 0, "내일": 1, "낼": 1, "모레": 2, "글피": 3}
    # '내일까지'·'모레에'처럼 조사가 붙어도(전엔 바로 뒤가 한글이면 놓침). '오늘날'·'내일모레'는 아님
    m = re.search(r"(?<![가-힣])(오늘|금일|내일|낼|모레|글피)(?=$|[^가-힣]|까지|에|부터|은|는|도|중|안|내로|밤|저녁|아침|오전|오후|낮|새벽)", t)
    if m:
        day = today + timedelta(days=rel[m.group(1)]); t = _strip(t, m); via = "rel"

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
            t = _strip(t, m); via = "week"

    if day is None:
        day, t = _period(t, today)
        via = "period" if day else via

    if day is None:   # 연도까지 적힌 날짜(2025.03.12 · 2026-12-11 · 2026년 12월 11일): 그 해 그대로(12/03 참고문헌 '2025.03.12'를 내년 3/12로 읽었음)
        m = re.search(r"(?<!\d)(20\d{2})\s?(?:[./-]|년)\s?(\d{1,2})\s?(?:[./-]|월)\s?(\d{1,2})(?!\d)(?:\s?일)?", t)
        if m:
            t = _strip(t, m)
            try:
                day = date(int(m.group(1)), int(m.group(2)), int(m.group(3))); via = "ymd"
            except ValueError:
                day = None

    if day is None:   # 12월 3일 · 12/3 · 12.3(점은 'v2.1'·'2.1.3' 같은 버전 번호는 뺌)
        m = re.search(r"(?<!\d)(\d{1,2})\s?월\s?(\d{1,2})\s?일|(?<![\d:])(\d{1,2})/(\d{1,2})(?![\d:/])"
                      r"|(?<![\d:A-Za-z.])(\d{1,2})\.(\d{1,2})(?![\d:]|\.\d)", t)
        if m:
            g = m.groups()
            mo, d = next((int(g[i]), int(g[i + 1])) for i in (0, 2, 4) if g[i])
            try:
                day = date(today.year, mo, d)
                if day < today - timedelta(days=60):
                    day = date(today.year + 1, mo, d)
                t = _strip(t, m); via = "dot" if g[4] else "md"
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
                day = date(y, mo, d); t = _strip(t, m); via = "d"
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
    return Quick(title=title, day=day or default_day or today, start=start, minutes=minutes, found=day is not None, via=via)


def _month_end(y: int, mo: int) -> date:
    return date(y, mo, calendar.monthrange(y, mo)[1])


def _next_month(d: date) -> tuple[int, int]:
    return (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)


def _period(t: str, today: date) -> tuple[date | None, str]:
    """요일·날짜 없이 기간으로 말한 마감(메모에 흔함). '~주까지'는 그 주 금요일(사용자 결정 12/03), 주말은 일요일."""
    monday = today - timedelta(days=today.weekday())
    m = re.search(r"(\d{1,2})\s?(일|주)\s?(안에|안으로|내에|내로|이내)", t)          # 3일 안에 · 2주 이내
    if m:
        n = int(m.group(1)) * (7 if m.group(2) == "주" else 1)
        return today + timedelta(days=n), _strip(t, m)
    m = re.search(r"(이번\s?주|금주|다음\s?주|담주|다다음\s?주)\s?(?:말|중|안|내)?\s?(까지|중으로|안에|내로|내에|중에)", t)
    if m:
        pre = m.group(1).replace(" ", "")
        week = 14 if pre == "다다음주" else 7 if pre in ("다음주", "담주") else 0
        return max(today, monday + timedelta(days=week + 4)), _strip(t, m)
    m = re.search(r"(이번\s?주\s?)?주말\s?(까지|전에|안에)", t)
    if m:
        return monday + timedelta(days=6), _strip(t, m)
    m = re.search(r"다음\s?달\s?(\d{1,2})\s?일", t)                                 # 다음달 5일까지
    if m:
        y, mo = _next_month(today)
        try:
            return date(y, mo, int(m.group(1))), _strip(t, m)
        except ValueError:
            pass
    m = re.search(r"(이번\s?달|이달|금월|다음\s?달|담달)\s?(?:말)?\s?(까지|안에|중으로|내로)|(월말)\s?(까지)?", t)
    if m:
        if m.group(1) and m.group(1).replace(" ", "") in ("다음달", "담달"):
            return _month_end(*_next_month(today)), _strip(t, m)
        return _month_end(today.year, today.month), _strip(t, m)
    return None, t


def to_range(q: Quick) -> tuple[float, float, bool]:
    if q.start is None:
        s = datetime(q.day.year, q.day.month, q.day.day)
        return s.timestamp(), (s + timedelta(days=1)).timestamp(), True
    s = datetime(q.day.year, q.day.month, q.day.day, q.start[0], q.start[1])
    return s.timestamp(), (s + timedelta(minutes=q.minutes)).timestamp(), False
