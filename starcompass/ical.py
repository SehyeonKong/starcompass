"""iCalendar(.ics) 읽기: 무들(호서대 LMS 코스모스) 달력 내보내기·.ics 파일. 바깥 라이브러리 없이 필요한 것만."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

DEADLINE_RE = re.compile(r"마감|제출|과제|퀴즈|시험|due|assignment|quiz|deadline|closes", re.I)


def _unfold(text: str) -> list[str]:
    lines = []
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _unescape(v: str) -> str:
    return re.sub(r"\\([nN,;\\])", lambda m: "\n" if m.group(1) in "nN" else m.group(1), v)


def _when(val: str, params: dict) -> tuple[float, bool]:
    """(epoch, 종일 여부)"""
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", val):
        d = date(int(val[:4]), int(val[4:6]), int(val[6:8]))
        return datetime(d.year, d.month, d.day).timestamp(), True
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z)?", val)
    if not m:
        raise ValueError(val)
    dt = datetime(*(int(x) for x in m.groups()[:5]), int(m.group(6) or 0))
    if m.group(7):
        return dt.replace(tzinfo=timezone.utc).timestamp(), False
    if "TZID" in params:
        try:
            return dt.replace(tzinfo=ZoneInfo(params["TZID"])).timestamp(), False
        except Exception:
            pass
    return dt.timestamp(), False   # 시간대 없으면 내 맥 시간


# 무들은 제목 뒤에 영어 꼬리를 붙여 보낸다 → (한국어 꼬리, 종류)
_MOODLE_TAIL = [
    (re.compile(r"\s+is due$", re.I), "마감", "deadline"),
    (re.compile(r"\s+closes$", re.I), "마감", "deadline"),
    (re.compile(r"\s+should be completed$", re.I), "마감", "deadline"),
    (re.compile(r"\s+opens$", re.I), "열림", "event"),
]


NO_SUBMIT_RE = re.compile(r"(별도\s*)?제출\s*(없음|없습니다|안\s*함|하지\s*않)")


def course_name(cats: str) -> str:
    """'네트워크프로그래밍(2026년도, 2학기, 0ADD6041, 01)' → '네트워크프로그래밍',
    '[EduTech-CTL]2026-2학기 AI 키스톤 멘토링' → 'AI 키스톤 멘토링'"""
    c = re.sub(r"\[[^\]]*\]", "", cats or "")
    c = re.sub(r"\(\d{4}년도[^)]*\)", "", c)
    c = re.sub(r"\d{4}(-\d학기|학년도)\s*", "", c)
    c = re.sub(r"-[A-Z]\d+(_\d+)+$", "", c.strip())
    return re.sub(r"\s+", " ", c).strip()[:30]


def tidy_moodle(e: dict) -> dict:
    """무들 일정을 읽기 좋게: 영어 꼬리 → 한국어, 과목 이름 붙이기, 며칠짜리 영상 수업은 끝나는 날을 기한으로."""
    title, kind = e["title"].strip(), e["kind"]
    for rx, ko, k in _MOODLE_TAIL:
        if rx.search(title):
            title, kind = f"{rx.sub('', title)} {ko}", k
            break
    else:
        if not e["all_day"] and e["end"] - e["start"] > 86400:   # 수강 기간(보통 1~2주) → 끝나는 때가 출석 기한
            title, kind = f"{title} 수강", "deadline"
            e = dict(e, start=e["end"] - 1)
    if kind == "deadline" and not e["all_day"]:
        t = datetime.fromtimestamp(e["start"])
        if (t.hour, t.minute, t.second) == (0, 0, 0):   # '25일 00:00 마감' = 24일 밤 → 하루 앞 23:59로 보여 준다
            e = dict(e, start=e["start"] - 60)
    if kind == "deadline" and not e["all_day"]:   # 마감은 '그 순간' → 자정을 넘겨 다음 날 칸에 찍히지 않게 1분짜리로
        d = datetime.fromtimestamp(e["start"])
        midnight = (datetime(d.year, d.month, d.day) + timedelta(days=1)).timestamp()
        e = dict(e, end=max(e["start"] + 1, min(e["start"] + 60, midnight - 1)))
    course = course_name(e["categories"])
    if course and course not in title:
        title = f"{title} · {course}"
    if NO_SUBMIT_RE.search(e.get("description") or ""):   # 설명에 '별도 제출 없음'이 있으면 제목에서 바로 보이게
        title = f"{title} (별도 제출 없음)"
    return dict(e, title=title, kind=kind)


def parse_ics(text: str) -> list[dict]:
    events, cur = [], None
    moodle = "Moodle" in (text or "")[:600]
    for line in _unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {}
            continue
        if line == "END:VEVENT":
            if cur and "start" in cur:
                start, all_day = cur["start"]
                end = cur.get("end", (None, all_day))[0]
                if end is None or end <= start:
                    end = start + (86400 if all_day else 3600)
                summary = cur.get("SUMMARY", "일정")
                desc = cur.get("DESCRIPTION", "")
                cats = cur.get("CATEGORIES", "")
                events.append(dict(uid=cur.get("UID") or f"{summary}@{start}", title=summary, start=start, end=end, all_day=all_day,
                                   description=desc, categories=cats,
                                   kind="deadline" if DEADLINE_RE.search(summary + " " + cats) else "event"))
            cur = None
            continue
        if cur is None or ":" not in line:
            continue
        head, _, val = line.partition(":")
        name, *ps = head.split(";")
        params = dict(p.split("=", 1) for p in ps if "=" in p)
        name = name.upper()
        try:
            if name == "DTSTART":
                cur["start"] = _when(val.strip(), params)
            elif name == "DTEND":
                cur["end"] = _when(val.strip(), params)
            elif name in ("SUMMARY", "DESCRIPTION", "UID", "CATEGORIES"):
                cur[name] = _unescape(val.strip())
        except ValueError:
            continue
    return [tidy_moodle(e) for e in events] if moodle else events
