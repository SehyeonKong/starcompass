"""아이폰 달력 맞추기(맥 캘린더 = iCloud로 아이폰과 같은 달력).

읽기: 아이폰 일정을 스타컴퍼스 달력에 보여 줌(provider='icloud'). 다른 곳에서 한 일을 따라오는 '동기화'라 묻지 않음(PRD §8).
      스타컴퍼스에선 보기만(고치기는 아이폰 달력에서). 끝냄 표시는 스타컴퍼스에만 남음.
쓰기: 아이폰의 '스타컴퍼스' 달력에만 넣음. 다른 달력은 건드리지 않음.
  - 내가 스타컴퍼스에서 넣은 일정, 확인 탭에서 승인한 제안(provider='local') → 바로
  - LMS 마감 → 확인 탭에서 '아이폰에 넣기'를 승인한 것만(push_state='push')
  - 스타컴퍼스에서 지우면 아이폰에서도 지움. 아이폰에서 지운 건 다시 만들지 않음(push_state='gone')
  - 마감엔 알림 두 개(하루 전 9시, 3시간 전). 끝내면 제목 앞에 ✓, 알림은 뺌
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime as _dt, timedelta as _td

from .ical import DEADLINE_RE
from .ports import CalendarError, Clock, DeviceCalendar
from .store import Store

log = logging.getLogger("starcompass")

CAL_TITLE = "스타컴퍼스"
PAST_DAYS, AHEAD_DAYS = 31, 366          # 읽는 기간
PUSH_PAST = 7 * 86400                    # 끝난 지 일주일 넘은 일정은 새로 넣지 않음
BATCH = 150
LMS_PROVIDERS = ("lms", "ics")
HOLIDAY_RE = re.compile(r"공휴일|휴일|holiday", re.I)


def default_skip(cals: list[dict]) -> list[str]:
    """공휴일 달력이 여럿이면(애플 구독 + 구글 등) 같은 날이 두 번 보이니 하나만 남김. 애플 구독 달력을 먼저."""
    hol = [c for c in cals if not c.get("writable") and HOLIDAY_RE.search(c.get("title") or "")]
    hol.sort(key=lambda c: c.get("type") != "subscription")
    return [c["id"] for c in hol[1:]]


def _day0(ts: float) -> float:
    d = _dt.fromtimestamp(ts)
    return _dt(d.year, d.month, d.day).timestamp()


def occurrence_key(e: dict) -> str:
    """반복 일정은 회차마다 같은 id라서 '원래 회차 날짜'를 붙임(옮겨도 그대로라 끝냄 표시가 안 사라짐)."""
    return f"{e['id']}@{int(e.get('occurrence') or e['start'])}" if e.get("recurring") else e["id"]


def day_end(ts: float, all_day: bool) -> float:
    """종일 일정 끝(아이폰은 마지막 날 23:59:59) → 스타컴퍼스는 다음 날 0시."""
    if not all_day:
        return ts
    d = _dt.fromtimestamp(ts)
    return ts if (d.hour, d.minute, d.second) == (0, 0, 0) else _day0(ts) + 86400


def alarms_for(e: dict, now: float) -> list[dict]:
    if e.get("kind") != "deadline" or e.get("done_at"):
        return []
    due = e["start_at"]
    d1 = (_dt.fromtimestamp(due) - _td(days=1)).replace(hour=9, minute=0, second=0, microsecond=0).timestamp()
    out = [dict(at=d1)] if d1 > now else []
    if due - 3 * 3600 > now and not e.get("all_day"):
        out.append(dict(offset=-3 * 3600))
    return out


@dataclass
class PhoneCalendar:
    store: Store
    clock: Clock
    device: DeviceCalendar
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)   # 두 번 겹쳐 맞추면 아이폰에 같은 일정이 둘 생김

    # ---- 설정 ----
    def _get(self, k: str, default: str = "") -> str:
        return self.store.get_setting("phone:" + k, default) or default

    def _set(self, k: str, v: str) -> None:
        self.store.set_setting("phone:" + k, v)

    def on(self) -> bool:
        return self._get("on") == "1"

    def push_on(self) -> bool:
        return self._get("push", "1") == "1"

    def skip(self) -> set[str]:
        try:
            return set(json.loads(self._get("skip", "[]")))
        except ValueError:
            return set()

    def state(self) -> dict:
        try:
            cals = json.loads(self._get("cals", "[]"))
        except ValueError:
            cals = []
        own, skip = self._get("cal_id"), self.skip()
        shown = [dict(c, on=c["id"] not in skip, color=c["color"] if re.fullmatch(r"#[0-9A-Fa-f]{6}", c.get("color") or "") else "#8A8F98")
                 for c in cals if c["id"] != own and c.get("type") != "birthday"]
        return dict(on=self.on(), push=self.push_on(), status=self._get("status", "not_determined"),
                    last=float(self._get("last", "0") or 0), note=self._get("note"), cals=shown)

    # ---- 연결 ----
    def connect(self) -> dict:
        """맥 허용 창 → 허용하면 켜고 바로 한 번 맞춤."""
        st = self.device.status()
        if st == "not_determined":
            st = self.device.request()
        self._set("status", st)
        if st != "full":
            return self.state()
        self._set("on", "1")
        try:
            self.sync()
        except CalendarError as e:
            self._set("note", f"실패: {e}")
        return self.state()

    def disconnect(self) -> None:
        """끊으면 아이폰 일정은 스타컴퍼스에서 내림. 아이폰의 '스타컴퍼스' 달력은 그대로 둠(지우려면 아이폰에서)."""
        self._set("on", "0")
        now = self.clock.now()
        with self.store.conn() as db:
            db.execute("UPDATE events SET deleted_at = ? WHERE provider = 'icloud' AND deleted_at IS NULL", (now,))
        self._set("note", "끊음")

    def set_push(self, on: bool) -> None:
        self._set("push", "1" if on else "0")

    def set_shown(self, shown_ids: list[str]) -> None:
        """보여 줄 달력만 남기기. 고르지 않은 달력은 다음 맞추기에서 내려감."""
        try:
            all_ids = {c["id"] for c in json.loads(self._get("cals", "[]"))}
        except ValueError:
            all_ids = set()
        self._set("skip", json.dumps(sorted(all_ids - set(shown_ids))))

    # ---- 맞추기 ----
    def sync(self) -> dict:
        with self._lock:
            return self._sync()

    def _sync(self) -> dict:
        if not self.on():
            return dict(skipped=True)
        st = self.device.status()
        self._set("status", st)
        if st != "full":
            self._set("note", "맥 설정에서 달력 권한이 꺼져 있어요" if st in ("denied", "restricted") else "연결이 필요해요")
            return dict(skipped=True, status=st)
        cals = self.device.calendars()
        self._set("cals", json.dumps(cals, ensure_ascii=False))
        if not self._get("skip_init"):          # 처음 한 번만 기본값(그 뒤엔 사용자가 고른 대로)
            self._set("skip", json.dumps(sorted(self.skip() | set(default_skip(cals)))))
            self._set("skip_init", "1")
        r = dict(self.pull())
        if self.push_on():
            r.update(self.push())
        self._set("last", str(self.clock.now()))
        note = f"아이폰 일정 {r['seen']}개"
        if self.push_on():
            note += f" · 아이폰에 {r['pushed_total']}개"
        if r.get("errors"):
            note += f" · 못 넣음 {r['errors']}"
        self._set("note", note)
        return r

    def pull(self) -> dict:
        with self.store.op("sync", "phone_pull", "아이폰 달력 가져오기", now=self.clock.now()):   # 바뀐 것만 이력에(동기화 등급)
            return self._pull()

    def _pull(self) -> dict:
        now = self.clock.now()
        a, b = now - PAST_DAYS * 86400, now + AHEAD_DAYS * 86400
        own = self._get("cal_id")
        bday = {c["id"] for c in json.loads(self._get("cals", "[]")) if c.get("type") == "birthday"}
        exclude = sorted((self.skip() | bday | {own}) - {""})
        seen, added, updated = set(), 0, 0
        for e in self.device.events(a, b, exclude):
            if e.get("cancelled") or e.get("calendar") in exclude or not e.get("id"):
                continue
            key = occurrence_key(e)
            if key in seen:
                continue
            seen.add(key)
            all_day = bool(e.get("all_day"))
            title = (e.get("title") or "제목 없음").strip()[:200]
            f = dict(title=title, start_at=float(e["start"]), end_at=day_end(float(e["end"]), all_day), all_day=int(all_day),
                     kind="deadline" if DEADLINE_RE.search(title) else "event", location=(e.get("location") or "")[:200] or None,
                     note_md=(e.get("notes") or "")[:2000], calendar_id=(e.get("calendar_title") or "")[:100] or None)
            old = self.store.event_by_external("icloud", key)
            if not old:
                eid = self.store.add_event(f["title"], f["start_at"], f["end_at"], all_day, now, note=f["note_md"],
                                           kind=f["kind"], provider="icloud", external_id=key, calendar_id=f["calendar_id"])
                if f["location"]:
                    self.store.update_event(eid, now, location=f["location"])
                added += 1
            elif old["deleted_at"] or any(old.get(k) != v for k, v in f.items()):
                self.store.update_event(old["id"], now, deleted_at=None, **f)
                updated += 1
        removed = 0
        with self.store.conn() as db:   # 기간 안에서 아이폰에 더 없는 것(지움·숨긴 달력) → 내림
            rows = db.execute("SELECT id, external_id FROM events WHERE provider = 'icloud' AND deleted_at IS NULL "
                              "AND start_at < ? AND end_at > ?", (b, a)).fetchall()
        for r in rows:
            if r["external_id"] not in seen:
                self.store.delete_event(r["id"], now)
                removed += 1
        return dict(seen=len(seen), added=added, updated=updated, removed=removed)

    def _want(self, e: dict, now: float) -> bool:
        if e["deleted_at"] or e.get("push_state") in ("gone", "skip"):
            return False
        if e["provider"] == "local":
            return bool(e.get("push_id")) or e["end_at"] > now - PUSH_PAST
        return e["provider"] in LMS_PROVIDERS and e.get("push_state") == "push"

    def payload(self, e: dict, now: float) -> dict:
        title = ("✓ " if e.get("done_at") else "") + e["title"]
        notes = "\n\n".join(x for x in ((e.get("note_md") or "").strip(), "스타컴퍼스에서 넣음") if x)
        return dict(title=title, start=e["start_at"], end=e["end_at"], all_day=bool(e["all_day"]), notes=notes,
                    alarms=alarms_for(e, now))

    def push(self) -> dict:
        now = self.clock.now()
        r = self.device.ensure_calendar(CAL_TITLE, self._get("cal_id") or None)
        if r["id"] != self._get("cal_id"):
            if self._get("cal_id"):   # 아이폰에서 '스타컴퍼스' 달력을 통째로 지웠으면 새로 만들어 다시 넣음
                with self.store.conn() as db:
                    db.execute("UPDATE events SET push_id = NULL, push_hash = NULL WHERE push_id IS NOT NULL")
                    db.execute("UPDATE events SET push_state = NULL WHERE push_state = 'gone'")
            self._set("cal_id", r["id"])
        cal_id = r["id"]
        with self.store.conn() as db:
            rows = [dict(x) for x in db.execute(
                "SELECT * FROM events WHERE provider IN ('local', 'lms', 'ics') AND (push_id IS NOT NULL OR deleted_at IS NULL)")]
        ops, plan = [], {}
        for e in rows:
            if self._want(e, now):
                pl = self.payload(e, now)
                h = hashlib.sha1(json.dumps(pl, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
                if e.get("push_id") and e.get("push_hash") == h:
                    continue
                ops.append(dict(op="upsert", key=str(e["id"]), id=e.get("push_id") or "", **pl))
                plan[str(e["id"])] = h
            elif e.get("push_id"):
                ops.append(dict(op="delete", key=str(e["id"]), id=e["push_id"]))
        done = errors = 0
        for i in range(0, len(ops), BATCH):
            for res in self.device.apply(cal_id, ops[i:i + BATCH]):
                eid = int(res["key"])
                if not res.get("ok"):
                    errors += 1
                    log.warning("아이폰 달력에 못 넣음 #%s: %s", eid, res.get("error"))
                elif res.get("missing"):
                    self.store.update_event(eid, now, push_id=None, push_hash=None, push_state="gone")
                elif str(eid) in plan:
                    self.store.update_event(eid, now, push_id=res.get("id") or None, push_hash=plan[str(eid)])
                    done += 1
                else:
                    self.store.update_event(eid, now, push_id=None, push_hash=None)
                    done += 1
        with self.store.conn() as db:
            total = db.execute("SELECT COUNT(*) FROM events WHERE push_id IS NOT NULL AND deleted_at IS NULL").fetchone()[0]
        return dict(pushed=done, pushed_total=total, errors=errors)

    # ---- 확인 탭: LMS 마감을 아이폰에 넣을지 ----
    def lms_waiting(self) -> list[dict]:
        if not (self.on() and self.push_on() and self._get("status") == "full"):
            return []
        with self.store.conn() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM events WHERE provider IN ('lms', 'ics') AND kind = 'deadline' AND deleted_at IS NULL "
                "AND done_at IS NULL AND push_state IS NULL AND start_at > ? ORDER BY start_at", (self.clock.now(),))]

    def decide_lms(self, ids: list[int], ok: bool) -> int:
        """미리 본 것만 바꿈(그사이 새로 들어온 LMS 마감은 다음 카드로)."""
        waiting = {e["id"] for e in self.lms_waiting()}
        n = 0
        for eid in ids:
            if eid in waiting:
                self.store.update_event(eid, self.clock.now(), push_state="push" if ok else "skip")
                n += 1
        return n
