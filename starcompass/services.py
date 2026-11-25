"""유스케이스: 넣기(→ 꺼내기 → 분류 → 색인), 찾기, 3D 구조 데이터."""
from __future__ import annotations

import mimetypes
import os
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass
from typing import Callable

from .domain import (DEFAULT_TREE, DONE, FAILED, KIND_FILE, KIND_LINK, KIND_NOTE, PENDING, SKIPPED,
                     Enrichment, Extracted, type_code)
from .adapters.rule_enricher import RuleEnricher, normalize
from .ports import Clock, ContentExtractor, Enricher, FetchError, PageFetcher
from .store import Store

URL_RE = re.compile(r"^https?://\S+$", re.I)
LONG_TEXT = 200          # PRD §7: Enter는 링크·200자 이상이면 저장, 짧으면 검색
MAX_FILE = 200 * 1024 * 1024


def decide_enter(text: str) -> str:
    """입력칸 Enter가 할 일(D17). ⌘Enter는 늘 'save'."""
    t = text.strip()
    if not t:
        return "none"
    return "save" if URL_RE.match(t) or len(t) >= LONG_TEXT else "search"


def safe_name(name: str) -> str:
    name = unicodedata.normalize("NFC", os.path.basename(name or "file")).replace(":", "/").replace("/", "_")
    name = re.sub(r"[\x00-\x1f]", "", name).strip(". ") or "file"
    return name[:120]


@dataclass
class Ingest:
    store: Store
    fetcher: PageFetcher
    extractor: ContentExtractor
    enricher: Enricher
    clock: Clock
    files_dir: str
    run: Callable = lambda fn, *a: fn(*a)   # 앱에서는 뒤 일꾼 스레드, 시험에서는 바로 실행
    after: Callable | None = None           # 정리가 끝난 뒤(예: 기한 찾기)

    # ---- 받기 (접수와 처리를 나눔: 받는 즉시 저장하고, 정리는 뒤에서) ----
    def add_text(self, text: str, as_note: bool = False, private: bool = False, channel: str = "input") -> int:
        t = (text or "").strip()
        if not t:
            raise ValueError("빈 글은 저장하지 않아요")
        if len(t) > 100_000:
            raise ValueError("글이 너무 길어요(10만 자까지)")
        now = self.clock.now()
        if URL_RE.match(t) and not as_note:
            iid = self.store.create_item(KIND_LINK, now, channel, raw=t, source_url=t, private=private)
        else:
            iid = self.store.create_item(KIND_NOTE, now, channel, raw=t, private=private)
        self.run(self.process, iid)
        return iid

    def add_file(self, file_name: str, data: bytes, private: bool = False, channel: str = "drop") -> int:
        if len(data) > MAX_FILE:
            raise ValueError("파일이 너무 커요(200MB까지)")
        now = self.clock.now()
        name = safe_name(file_name)
        lt = time.localtime(now)
        folder = os.path.join(self.files_dir, f"{lt.tm_year:04d}", f"{lt.tm_mon:02d}")
        os.makedirs(folder, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", lt) + f"-{int(now * 1000) % 1000:03d}-{secrets.token_hex(2)}"
        path = os.path.join(folder, f"{stamp}-{name}")
        with open(path, "wb") as f:
            f.write(data)
        iid = self.store.create_item(KIND_FILE, now, channel, raw=name, private=private)
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        self.store.save_content(iid, Extracted(os.path.splitext(name)[0], "", "pending"), now, path, name, mime, len(data))
        self.run(self.process, iid)
        return iid

    def add_prefetched(self, url: str, title: str, text: str, channel: str = "seed") -> int:
        """예시 자료용: 받아 온 것처럼 제목·본문을 넣고 분류·색인만 돌림."""
        now = self.clock.now()
        iid = self.store.create_item(KIND_LINK, now, channel, raw=url, source_url=url)
        self.store.save_content(iid, Extracted(title, text, "seed"), now)
        self.store.set_state(iid, now, extract_state=DONE)
        self.run(self.process, iid)
        return iid

    # ---- 처리: 꺼내기 → 분류·요약 → 색인. 단계마다 상태를 남겨 멈춰도 이어서 할 수 있음 ----
    def process(self, iid: int) -> None:
        it = self.store.get(iid)
        if not it:
            return
        now = self.clock.now
        if it["extract_state"] == PENDING:
            ex, err = self._extract(it)
            self.store.save_content(iid, ex, now())
            self.store.set_state(iid, now(), error=err, extract_state=DONE if ex.method != "failed" else FAILED)
            it = self.store.get(iid)
        if it["ai_state"] == PENDING:
            if it["private"]:
                # 비공개: AI에 보내지 않음(PRD S10). 기타·모음에 두고 확인 필요로
                self.store.save_enrichment(iid, Enrichment("기타", "모음", 0.0, "", [], model="private"), now(), review_reason="private_uncategorized")
                self.store.set_state(iid, now(), ai_state=SKIPPED)
            else:
                en = self.enricher.enrich(it["title"], it["text"] or "")
                low = en.confidence < RuleEnricher.LOW_CONFIDENCE
                self.store.save_enrichment(iid, en, now(), review_reason="low_confidence" if low else None)
                self.store.set_state(iid, now(), ai_state=DONE)
        self.store.reindex(iid)
        self.store.set_state(iid, now(), index_state=DONE)
        if self.after:
            try:
                self.after(iid)          # 기한 찾기가 실패해도 자료 정리는 끝난 것
            except Exception:
                import logging
                logging.getLogger("starcompass").exception("정리 뒤 작업 실패 %s", iid)

    def _extract(self, it: dict) -> tuple[Extracted, str | None]:
        if it["kind"] == KIND_LINK:
            try:
                ctype, body = self.fetcher.fetch(it["source_url"])
            except FetchError as e:
                return Extracted(it["source_url"], "", "failed", str(e)), str(e)
            if "html" in ctype or body.lstrip().startswith("<"):
                return self.extractor.extract_html(body, it["source_url"]), None
            return Extracted(it["source_url"], body[:200_000], "text"), None
        if it["kind"] == KIND_NOTE:
            raw = self.store_raw(it["id"])
            first = raw.strip().splitlines()[0].strip() if raw.strip() else ""
            title = first if len(first) <= 60 else first[:58] + "…"
            return Extracted(title, raw, "note"), None
        return self.extractor.extract_file(it["file_path"], it["file_name"]), None

    def store_raw(self, iid: int) -> str:
        with self.store.conn() as db:
            r = db.execute("SELECT raw_payload FROM captures WHERE item_id = ? ORDER BY id LIMIT 1", (iid,)).fetchone()
            return (r["raw_payload"] or "") if r else ""

    def resume(self) -> int:
        """켤 때 덜 끝난 자료를 이어서 정리(놓친 작업 따라잡기의 작은 판)."""
        ids = self.store.unfinished()
        for iid in ids:
            self.run(self.process, iid)
        return len(ids)

    def move(self, iid: int, sub_id: int) -> None:
        self.store.set_override(iid, "category_id", str(sub_id), self.clock.now())
        self.store.reindex(iid)

    def set_note(self, iid: int, body: str) -> None:
        self.store.set_note(iid, body, self.clock.now())
        self.store.reindex(iid)

    def set_title(self, iid: int, title: str) -> None:
        self.store.set_override(iid, "title", title.strip(), self.clock.now())
        self.store.reindex(iid)

    def delete(self, iid: int) -> None:
        path = self.store.delete(iid)
        if path and os.path.abspath(path).startswith(os.path.abspath(self.files_dir)) and os.path.exists(path):
            os.remove(path)


# ---------------- 찾기 ----------------
STOP = {"잘한", "좋은", "괜찮은", "유명한", "어떤", "찾아줘", "찾아", "알려줘", "보여줘", "예시", "관련", "자료", "좀", "뭐", "있어", "있나", "거", "것", "내가", "저장한", "저장했던", "했던"}
PARTICLES = ("에서는", "에서", "으로", "에게", "까지", "부터", "처럼", "이랑", "랑", "은", "는", "이", "가", "을", "를", "의", "에", "로", "와", "과", "도", "만")
W_TITLE, W_TAGS, W_SUMMARY, W_BODY, W_NOTE, W_PATH, W_RELATED_SUB = 6, 4, 3, 1, 3, 3, 4


def terms_of(q: str) -> list[str]:
    out = []
    for w in re.split(r"[\s,.;:!?()\[\]\"'·]+", normalize(q)):
        if not w or w in STOP:
            continue
        for p in PARTICLES:
            if len(w) > len(p) + 1 and w.endswith(p):
                w = w[: -len(p)]
                break
        if w and w not in STOP and w not in out and not re.fullmatch(r"[\d\W_]+", w):   # 숫자만 있는 낱말은 빼기
            out.append(w)
    return out


@dataclass
class Search:
    store: Store

    def run(self, q: str, limit: int = 40) -> dict:
        terms = terms_of(q)
        if not terms:
            return dict(q=q, terms=[], results=[], related_subs=[])
        # 낱말이 소분류 이름·규칙 낱말에 닿으면 그 소분류 자료도 후보로 (말로 찾기의 흉내)
        related = []
        for cat in DEFAULT_TREE:
            for sub in cat.subs:
                keys = [normalize(sub.name)] + [normalize(k) for k in sub.keywords]
                if any(t in k or (len(k) >= 2 and k in t) for t in terms for k in keys):
                    related.append(self.store.sub_id(cat.name, sub.name))
        cand: dict[int, float] = {}
        for t in terms:
            for iid in self.store.fts_ids(t):
                cand[iid] = cand.get(iid, 0)
        items = self.store.list(limit=500, ids=list(cand))
        if related:
            seen = {it["id"] for it in items}
            for sid in related:
                items += [it for it in self.store.list(limit=200, sub_id=sid) if it["id"] not in seen]
                seen = {it["id"] for it in items}
        scored = []
        for it in items:
            fields = [(normalize(it["title"]), W_TITLE), (normalize(" ".join(it["tags"])), W_TAGS), (normalize(it["summary"] or ""), W_SUMMARY),
                      (normalize(it["text"] or ""), W_BODY), (normalize(it["note"] or ""), W_NOTE),
                      (normalize(f'{it["cat_name"]} {it["sub_name"]}'), W_PATH)]
            score, hit_terms = 0.0, 0
            for t in terms:
                s = sum(min(text.count(t), 3) * w for text, w in fields)
                if s:
                    hit_terms += 1
                score += s
            if it["sub_id"] in related:
                score += W_RELATED_SUB
            if score <= 0:
                continue
            score *= 1 + hit_terms / len(terms)       # 낱말을 많이 맞힐수록 위로
            scored.append((score, it))
        scored.sort(key=lambda x: (-x[0], -x[1]["created_at"]))
        results = []
        for s, it in scored[:limit]:
            snip = snippet(it, terms)
            title_n = normalize(it["title"])
            if normalize("".join(t for t, _ in snip)).strip(" …") == title_n.strip() or any(t in title_n for t in terms):
                snip = []   # 제목에 이미 보이면 요약 줄은 숨김(글자 적게)
            results.append(dict(item=it, score=round(s, 1), snippet=snip))
        subs = []
        for sid in related:
            c, s = self.store.sub_path(sid)
            subs.append(f"{c} › {s}")
        return dict(q=q, terms=terms, results=results, related_subs=subs)


def snippet(it: dict, terms: list[str], width: int = 70) -> list[tuple[str, bool]]:
    """본문에서 낱말 둘레를 잘라 [(글, 강조 여부)]로. 화면에서 이스케이프하고 강조만 <mark>."""
    src = " ".join((it["summary"] or it["text"] or it["note"] or "").split())
    if not src:
        return []
    low = normalize(src)
    pos = min((low.find(t) for t in terms if low.find(t) >= 0), default=-1)
    start = max(0, pos - width // 3) if pos >= 0 else 0
    piece = src[start:start + width * 2]
    prefix, suffix = ("…" if start > 0 else ""), ("…" if start + width * 2 < len(src) else "")
    if not terms:
        return [(prefix + piece + suffix, False)]
    pat = re.compile("|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)), re.I)
    out, last = [], 0
    for m in pat.finditer(piece):
        if m.start() > last:
            out.append((piece[last:m.start()], False))
        out.append((m.group(0), True))
        last = m.end()
    if last < len(piece):
        out.append((piece[last:], False))
    if prefix:
        out.insert(0, (prefix, False))
    if suffix:
        out.append((suffix, False))
    return out


# ---------------- 3D 구조 데이터 ----------------
@dataclass
class Graph:
    store: Store
    clock: Clock

    def export(self) -> dict:
        """3D 엔진(sc-engine.js)이 받는 모양: 대분류 > 소분류 > [제목, 모양, 며칠 전, 자료 id]."""
        now = self.clock.now()
        tree = self.store.tree()
        items = self.store.list(limit=100_000)
        by_sub: dict[int, list] = {}
        for it in items:
            days = max(0, int((now - it["created_at"]) // 86400))
            by_sub.setdefault(it["sub_id"], []).append([it["title"] or "(제목 없음)", type_code(it["kind"], it["file_name"]), days, it["id"]])
        tags = {s.name: list(s.keywords[:3]) for c in DEFAULT_TREE for s in c.subs}
        cats = []
        for ci, c in enumerate(tree):
            cats.append(dict(id=f"c{c['id']}", name=c["name"],
                             subs=[dict(id=s["id"], name=s["name"], tags=tags.get(s["name"], []), items=by_sub.get(s["id"], [])) for s in c["subs"]]))
        return dict(today=time.strftime("%Y-%m-%d", time.localtime(now)), categories=cats, bundles=[], live=True)


# ---------------- 달력 ----------------
import calendar as _cal
from datetime import date as _date, datetime as _dt, timedelta as _td

from .quickdate import parse_quick, to_range

WEEKDAY = "월화수목금토일"


@dataclass
class Calendar:
    """지금은 스타컴퍼스 안 일정(local). 2단계에서 iCloud 읽기 어댑터를 같은 모양으로 붙임."""
    store: Store
    clock: Clock

    def today(self) -> _date:
        return _dt.fromtimestamp(self.clock.now()).date()

    def month(self, ym: str | None, sel: str | None) -> dict:
        today = self.today()
        try:
            y, m = (int(x) for x in (ym or "").split("-"))
            first = _date(y, m, 1)
        except ValueError:
            first = today.replace(day=1)
        try:
            chosen = _date.fromisoformat(sel) if sel else (today if today.replace(day=1) == first else first)
        except ValueError:
            chosen = first
        grid_start = first - _td(days=(first.weekday() + 1) % 7)          # 일요일부터
        days = [grid_start + _td(days=i) for i in range(42)]
        a = _dt(days[0].year, days[0].month, days[0].day).timestamp()
        b = (_dt(days[-1].year, days[-1].month, days[-1].day) + _td(days=1)).timestamp()
        evs = self.store.events_between(a, b)
        count: dict[_date, list] = {}
        for e in evs:
            d0 = _dt.fromtimestamp(e["start_at"]).date()
            d1 = _dt.fromtimestamp(e["end_at"] - 1).date()
            d = d0
            while d <= d1 and d <= days[-1]:
                count.setdefault(d, []).append("due" if e.get("kind") == "deadline" and not e.get("done_at") else "ev")
                d += _td(days=1)
        weeks = [days[i:i + 7] for i in range(0, 42, 7)]
        if weeks[-1][0].month != first.month:
            weeks = weeks[:-1]
        prev = (first - _td(days=1)).replace(day=1)
        nxt = (first + _td(days=32)).replace(day=1)
        cells = [[dict(d=d, iso=d.isoformat(), n=len(count.get(d, [])), dots=sorted(count.get(d, []))[:3], other=d.month != first.month, today=d == today, sel=d == chosen) for d in w] for w in weeks]
        return dict(first=first, chosen=chosen, weeks=cells, prev=prev.strftime("%Y-%m"), next=nxt.strftime("%Y-%m"),
                    ym=first.strftime("%Y-%m"), day_label=f"{chosen.month}월 {chosen.day}일 {WEEKDAY[chosen.weekday()]}",
                    events=self.day(chosen))

    def day(self, d: _date) -> list[dict]:
        a = _dt(d.year, d.month, d.day).timestamp()
        out = []
        for e in self.store.events_between(a, a + 86400):
            e["time"] = "종일" if e["all_day"] else _dt.fromtimestamp(e["start_at"]).strftime("%H:%M")
            out.append(e)
        return out

    def quick_add(self, text: str, day: str | None) -> dict:
        t = (text or "").strip()
        if not t:
            raise ValueError("빈 일정은 넣지 않아요")
        try:
            default = _date.fromisoformat(day) if day else None
        except ValueError:
            default = None
        q = parse_quick(t, self.today(), default)
        s, e, all_day = to_range(q)
        eid = self.store.add_event(q.title[:200], s, e, all_day, self.clock.now())
        return dict(id=eid, day=q.day.isoformat(), title=q.title)

    def update(self, eid: int, title: str, day: str, start: str, end: str, all_day: bool, note: str) -> None:
        d = _date.fromisoformat(day)
        if not all_day and not start:
            start = "09:00"          # 종일을 끄면 아침 9시로
        if all_day:
            s = _dt(d.year, d.month, d.day); e = s + _td(days=1); all_day = True
        else:
            hh, mm = (int(x) for x in start.split(":"))
            s = _dt(d.year, d.month, d.day, hh, mm)
            if end:
                eh, em = (int(x) for x in end.split(":"))
                e = _dt(d.year, d.month, d.day, eh, em)
                if e <= s:
                    e = s + _td(hours=1)
            else:
                e = s + _td(hours=1)
        self.store.update_event(eid, self.clock.now(), title=(title.strip() or "일정")[:200], start_at=s.timestamp(),
                                end_at=e.timestamp(), all_day=int(all_day), note_md=note)

    def view(self, eid: int) -> dict | None:
        e = self.store.get_event(eid)
        if not e:
            return None
        s, en = _dt.fromtimestamp(e["start_at"]), _dt.fromtimestamp(e["end_at"])
        e.update(day=s.date().isoformat(), start=s.strftime("%H:%M"), end=en.strftime("%H:%M"),
                 label=f"{s.month}월 {s.day}일 {WEEKDAY[s.weekday()]}" + ("" if e["all_day"] else f" · {s:%H:%M}–{en:%H:%M}"))
        return e


# ---------------- 기한·약속 제안 ----------------
from .deadlines import find_mentions


@dataclass
class Deadlines:
    """자료에서 찾은 기한·약속 → 확인 탭 제안 → 승인하면 달력에(D-day 표시)."""
    store: Store
    clock: Clock

    def scan(self, iid: int) -> int:
        it = self.store.get(iid)
        if not it or it["private"]:
            return 0      # 비공개는 건드리지 않음
        base = _dt.fromtimestamp(it["created_at"]).date()
        today = _dt.fromtimestamp(self.clock.now()).date()
        n = 0
        for m in find_mentions(it["title"], it["text"] or it["note"] or "", base, today):
            payload = dict(title=m.title, day=m.day.isoformat(), start=f"{m.start[0]:02d}:{m.start[1]:02d}" if m.start else None,
                           kind=m.kind, line=m.line[:160], item_title=it["title"])
            key = f"item:{iid}:{m.day.isoformat()}:{normalize(m.title)}"
            if self.store.add_proposal("add_event", payload, self.clock.now(), item_id=iid, dedupe_key=key):
                n += 1
        return n

    def backfill(self) -> int:
        """이미 넣어 둔 자료도 한 번 훑기(버전이 바뀌면 다시)."""
        if self.store.get_setting("deadline_scan") == "v1":
            return 0
        n = sum(self.scan(it["id"]) for it in self.store.list(limit=100_000))
        self.store.set_setting("deadline_scan", "v1")
        return n

    def approve(self, pid: int) -> int | None:
        p = self.store.get_proposal(pid)
        if not p or p["status"] != "pending":
            return None
        pl = p["payload"]
        q_day = _date.fromisoformat(pl["day"])
        if pl.get("start"):
            hh, mm = (int(x) for x in pl["start"].split(":"))
            s = _dt(q_day.year, q_day.month, q_day.day, hh, mm); e = s + _td(hours=1); all_day = False
        else:
            s = _dt(q_day.year, q_day.month, q_day.day); e = s + _td(days=1); all_day = True
        eid = self.store.add_event(pl["title"], s.timestamp(), e.timestamp(), all_day, self.clock.now(),
                                   kind=pl.get("kind", "event"), provider="local", item_id=p["item_id"])
        self.store.resolve_proposal(pid, "approved", self.clock.now())
        return eid

    def dismiss(self, pid: int) -> None:
        self.store.resolve_proposal(pid, "dismissed", self.clock.now())


def dday(due: float, now: float) -> dict:
    """D-day 글자와 색 단계: 1일 이내(지남 포함) red, 2~3일 orange, 4~7일 green, 그 뒤 blue."""
    d = (_dt.fromtimestamp(due).date() - _dt.fromtimestamp(now).date()).days
    label = "D-day" if d == 0 else (f"D-{d}" if d > 0 else f"D+{-d}")
    tone = "red" if d <= 1 else "orange" if d <= 3 else "green" if d <= 7 else "blue"
    return dict(days=d, label=label, tone=tone)


# ---------------- LMS·달력 가져오기 ----------------
from .ical import parse_ics

WEEK_SECONDS = 7 * 86400


@dataclass
class LmsSync:
    """호서대 LMS(무들 코스모스) 달력 내보내기 주소를 1주일마다 가져와 달력에 반영.
    외부 원본을 그대로 맞추는 '동기화' 등급이라 승인 없이 반영(PRD §8). 과제·마감은 기한(D-day)으로."""
    store: Store
    fetcher: PageFetcher
    clock: Clock

    def url(self) -> str:
        return self.store.get_setting("lms_ical_url", "") or ""

    def set_url(self, url: str) -> None:
        url = url.strip()
        if url and not re.match(r"^https://", url, re.I):
            raise ValueError("https 주소만 받아요")
        self.store.set_setting("lms_ical_url", url)

    def status(self) -> dict:
        last = float(self.store.get_setting("lms_last_sync", "0") or 0)
        return dict(url=bool(self.url()), last=last, note=self.store.get_setting("lms_last_status", "") or "",
                    due=bool(self.url()) and self.clock.now() - last > WEEK_SECONDS)

    def import_ics(self, text: str, provider: str) -> dict:
        events = parse_ics(text)
        now = self.clock.now()
        added = updated = 0
        seen = set()
        for e in events:
            seen.add(e["uid"])
            old = self.store.event_by_external(provider, e["uid"])
            if old:
                if (old["title"], old["start_at"], old["end_at"]) != (e["title"], e["start"], e["end"]) or old["deleted_at"]:
                    self.store.update_event(old["id"], now, title=e["title"], start_at=e["start"], end_at=e["end"],
                                            all_day=int(e["all_day"]), kind=e["kind"], deleted_at=None)
                    updated += 1
            else:
                self.store.add_event(e["title"][:200], e["start"], e["end"], e["all_day"], now, note=e["description"][:2000],
                                     kind=e["kind"], provider=provider, external_id=e["uid"], calendar_id=e["categories"][:100] or None)
                added += 1
        removed = 0
        if provider == "lms":   # LMS에서 사라진 앞으로의 일정은 지움
            with self.store.conn() as db:
                for r in db.execute("SELECT id, external_id FROM events WHERE provider='lms' AND deleted_at IS NULL AND start_at > ?", (now,)).fetchall():
                    if r["external_id"] not in seen:
                        db.execute("UPDATE events SET deleted_at = ? WHERE id = ?", (now, r["id"])); removed += 1
        return dict(total=len(events), added=added, updated=updated, removed=removed,
                    deadlines=sum(1 for e in events if e["kind"] == "deadline"))

    def sync(self) -> dict:
        url = self.url()
        if not url:
            raise ValueError("LMS 달력 주소가 없어요")
        try:
            _, body = self.fetcher.fetch(url)
            if "BEGIN:VCALENDAR" not in body:
                raise FetchError("달력 파일이 아니에요(로그인 화면이 왔을 수 있어요)")
            r = self.import_ics(body, "lms")
            note = f"과제·마감 {r['deadlines']}개 · 새로 {r['added']}"
        except FetchError as e:
            r, note = None, f"실패: {e}"
        # 실패하면 6시간 뒤 다시(1주를 기다리지 않음)
        self.store.set_setting("lms_last_sync", str(self.clock.now() if r is not None else self.clock.now() - WEEK_SECONDS + 6 * 3600))
        self.store.set_setting("lms_last_status", note)
        return dict(ok=r is not None, note=note, **(r or {}))
