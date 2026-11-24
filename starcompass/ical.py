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


def parse_ics(text: str) -> list[dict]:
    events, cur = [], None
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
    return events
