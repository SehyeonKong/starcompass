"""LMS 제출 확인(사용자 요청 12/02): 제출한 과제·응시한 퀴즈·다 본 영상의 LMS 마감을 저절로 '끝냄'으로.

- 로그인은 한 번: 비밀번호는 LMS에만 보내고 버림, 받은 앱 열쇠(토큰)만 맥 키체인에.
- 읽기만: 과제=제출 상태, 퀴즈=끝낸 응시, 그 밖(영상 등)=LMS 이수 표시. 확실한 것만 끝냄(모르면 그대로).
- 끝냄은 '동기화' 기록으로 남아 되돌릴 수 있음. 끝냈던 걸 다시 열진 않음(사용자가 손으로 끝낸 것도 있으니).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .adapters.moodle import MoodleClient, MoodleError
from .ports import Clock
from .store import Store

log = logging.getLogger("starcompass")

TOKEN_SECRET = "lms_ws_token"
DEFAULT_BASE = "https://learn.hoseo.ac.kr"
EVENT_ID = re.compile(r"^(\d+)@")
LOOK_BACK, LOOK_AHEAD = 45 * 86400, 120 * 86400
CHECK_EVERY = 3 * 3600


@dataclass
class LmsSubmissions:
    store: Store
    clock: Clock
    secrets: object
    lms_url: callable = lambda: ""                       # 달력 주소(있으면 그 학교 주소를 씀)
    client_for: callable = field(default=lambda base: MoodleClient(base))

    def base(self) -> str:
        u = urlparse(self.lms_url() or "")
        return f"https://{u.hostname}" if u.scheme == "https" and u.hostname else DEFAULT_BASE

    def token(self) -> str:
        return self.secrets.get(TOKEN_SECRET) or ""

    def status(self) -> dict:
        last = float(self.store.get_setting("lms_done_last", "0") or 0)
        return dict(on=bool(self.token()), last=last, note=self.store.get_setting("lms_done_note", "") or "",
                    due=bool(self.token()) and self.clock.now() - last > CHECK_EVERY)

    # ---- 연결 ----
    def login(self, username: str, password: str) -> dict:
        username = (username or "").strip()
        if not username or not password:
            raise ValueError("아이디와 비밀번호를 넣어 주세요")
        c = self.client_for(self.base())
        try:
            tok = c.login(username, password)
        except MoodleError as e:
            raise ValueError(str(e)) from None
        finally:
            password = ""                                   # 더 들고 있지 않음
        self.secrets.set(TOKEN_SECRET, tok)
        return self.check()

    def logout(self) -> None:
        self.secrets.delete(TOKEN_SECRET)
        self.store.set_setting("lms_done_note", "")

    # ---- 확인 ----
    def open_lms_events(self) -> list[dict]:
        now = self.clock.now()
        with self.store.conn() as db:
            rows = db.execute("SELECT id, title, external_id, start_at FROM events WHERE provider='lms' AND deleted_at IS NULL "
                              "AND done_at IS NULL AND start_at BETWEEN ? AND ?", (now - LOOK_BACK, now + LOOK_AHEAD)).fetchall()
        out = []
        for r in rows:
            m = EVENT_ID.match(r["external_id"] or "")
            if m:
                out.append(dict(r, mid=int(m.group(1))))
        return out

    def check(self) -> dict:
        tok = self.token()
        if not tok:
            raise ValueError("LMS 로그인이 안 되어 있어요")
        c = self.client_for(self.base())
        try:
            r = self._check(c, tok)
            note = f"끝낸 것 {r['done']}개 확인" if r["done"] else "새로 끝낸 것 없음"
        except MoodleError as e:
            if e.code in ("invalidtoken", "accessexception"):
                self.secrets.delete(TOKEN_SECRET)
                note = "LMS 로그인이 풀렸어요 — ⚙에서 다시 연결해 주세요"
            else:
                note = f"실패: {e}"
            r = dict(checked=0, done=0, ok=False)
        self.store.set_setting("lms_done_last", str(self.clock.now()))
        self.store.set_setting("lms_done_note", note)
        return dict(r, note=note)

    def _check(self, c: MoodleClient, tok: str) -> dict:
        evs = self.open_lms_events()
        if not evs:
            return dict(checked=0, done=0, ok=True)
        userid = c.call(tok, "core_webservice_get_site_info")["userid"]
        got = c.call(tok, "core_calendar_get_calendar_events",
                     events={"eventids": [e["mid"] for e in evs]}, options={"userevents": 0, "siteevents": 0})
        by_id = {int(x["id"]): x for x in (got.get("events") or [])}
        completion: dict[int, dict] = {}

        def comp(courseid: int) -> dict:
            if courseid not in completion:
                try:
                    st = c.call(tok, "core_completion_get_activities_completion_status", courseid=courseid, userid=userid)
                    completion[courseid] = {(s.get("modname"), int(s.get("instance", 0))): s for s in st.get("statuses", [])}
                except MoodleError as e:          # 이 과목은 이수 표시를 안 씀
                    log.info("LMS 이수 상태 못 읽음(과목 %s): %s", courseid, e.code)
                    completion[courseid] = {}
            return completion[courseid]

        finished = []
        for e in evs:
            m = by_id.get(e["mid"])
            if not m or not m.get("instance"):
                continue
            try:
                if self._finished(c, tok, m, comp):
                    finished.append(e)
            except MoodleError as ex:
                if ex.code in ("invalidtoken", "accessexception"):
                    raise
                log.info("LMS 상태 못 읽음(%s %s): %s", m.get("modulename"), m.get("instance"), ex.code)
        if finished:
            now = self.clock.now()
            with self.store.op("sync", "lms_done", f"LMS 제출 확인 {len(finished)}개 끝냄", now=now):
                for e in finished:
                    self.store.update_event(e["id"], now, done_at=now)
        return dict(checked=len(evs), done=len(finished), ok=True, titles=[e["title"] for e in finished])

    @staticmethod
    def _finished(c: MoodleClient, tok: str, m: dict, comp) -> bool:
        mod, inst = m.get("modulename"), int(m["instance"])
        if mod == "assign":                               # 과제: 제출했는지(초안·새로 만듦은 아님)
            s = c.call(tok, "mod_assign_get_submission_status", assignid=inst)
            la = s.get("lastattempt") or {}
            sub = la.get("submission") or la.get("teamsubmission") or {}
            return sub.get("status") == "submitted"
        if mod == "quiz":                                 # 퀴즈: 끝낸 응시가 하나라도
            a = c.call(tok, "mod_quiz_get_user_attempts", quizid=inst, status="finished")
            return bool(a.get("attempts"))
        st = comp(int(m.get("courseid") or 0)).get((mod, inst))   # 그 밖(영상 등): LMS 이수 표시
        return bool(st) and int(st.get("state", 0)) in (1, 2)
