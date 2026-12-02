"""LMS 제출 확인: 가짜 무들로. 과제=제출 상태, 퀴즈=끝낸 응시, 그 밖=이수 표시. 비밀번호는 어디에도 안 남음."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from starcompass.adapters.moodle import MoodleClient, MoodleError, flatten
from starcompass.lms_status import TOKEN_SECRET, LmsSubmissions
from starcompass.store import Store
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def ts(*a):
    return datetime(*a).timestamp()


class MemSecrets:
    def __init__(self):
        self.d = {}

    def get(self, k):
        return self.d.get(k)

    def set(self, k, v):
        self.d[k] = v

    def delete(self, k):
        self.d.pop(k, None)


class FakeMoodle:
    """event 11=과제(제출함), 12=과제(초안), 13=퀴즈(응시 끝), 14=영상(이수), 15=영상(안 봄)"""
    def __init__(self, bad_token=False):
        self.calls, self.logins, self.bad_token = [], [], bad_token
        self.events = {11: ("assign", 101, 7), 12: ("assign", 102, 7), 13: ("quiz", 201, 7), 14: ("vod", 301, 8), 15: ("vod", 302, 8)}

    def login(self, username, password):
        self.logins.append(username)
        if password != "맞는비번":
            raise MoodleError("아이디나 비밀번호가 맞지 않아요", "invalidlogin")
        return "tok-abc"

    def call(self, token, fn, **p):
        self.calls.append(fn)
        if self.bad_token:
            raise MoodleError("Invalid token", "invalidtoken")
        if fn == "core_webservice_get_site_info":
            return {"userid": 55}
        if fn == "core_calendar_get_calendar_events":
            ids = p["events"]["eventids"]
            return {"events": [dict(id=i, modulename=self.events[i][0], instance=self.events[i][1], courseid=self.events[i][2]) for i in ids if i in self.events]}
        if fn == "mod_assign_get_submission_status":
            return {"lastattempt": {"submission": {"status": "submitted" if p["assignid"] == 101 else "draft"}}}
        if fn == "mod_quiz_get_user_attempts":
            return {"attempts": [{"id": 1, "state": "finished"}] if p["quizid"] == 201 else []}
        if fn == "core_completion_get_activities_completion_status":
            if p["courseid"] == 7:
                raise MoodleError("completion off", "nopermissions")
            return {"statuses": [dict(cmid=1, modname="vod", instance=301, state=1), dict(cmid=2, modname="vod", instance=302, state=0)]}
        raise AssertionError(fn)


def setup(tmp_path, moodle):
    st, clock, sec = Store(str(tmp_path / "t.db")), FakeClock(), MemSecrets()
    clock.t = ts(2026, 12, 2, 10)
    ids = {}
    for mid, title in ((11, "과제1"), (12, "과제2"), (13, "퀴즈"), (14, "영상1"), (15, "영상2"), (99, "모르는 것")):
        due = ts(2026, 11, 30, 23, 59)
        ids[mid] = st.add_event(title, due, due + 60, False, clock.t, kind="deadline", provider="lms", external_id=f"{mid}@learn.hoseo.ac.kr")
    lw = LmsSubmissions(st, clock, sec, lms_url=lambda: "https://learn.hoseo.ac.kr/calendar/export_execute.php?x", client_for=lambda base: moodle)
    return st, sec, lw, ids


def done_titles(st):
    with st.conn() as db:
        return sorted(r["title"] for r in db.execute("SELECT title FROM events WHERE done_at IS NOT NULL"))


def test_login_keeps_only_token_and_marks_finished(tmp_path):
    m = FakeMoodle()
    st, sec, lw, ids = setup(tmp_path, m)
    with pytest.raises(ValueError, match="맞지 않"):
        lw.login("20231234", "틀린비번")
    assert TOKEN_SECRET not in sec.d
    r = lw.login("20231234", "맞는비번")
    assert sec.d == {TOKEN_SECRET: "tok-abc"}                         # 비밀번호는 어디에도 안 남음
    assert r["done"] == 3 and done_titles(st) == ["과제1", "영상1", "퀴즈"]   # 초안·안 본 영상·모르는 것은 그대로
    with st.conn() as db:
        assert "맞는비번" not in " ".join(str(v) for row in db.execute("SELECT key, value FROM settings") for v in row)
    ops = st.ops()
    assert ops[0]["actor"] == "sync" and "LMS 제출 확인" in ops[0]["summary"]   # 기록에 남아 되돌릴 수 있음
    assert set(m.calls) <= {"core_webservice_get_site_info", "core_calendar_get_calendar_events", "mod_assign_get_submission_status",
                            "mod_quiz_get_user_attempts", "core_completion_get_activities_completion_status"}
    r2 = lw.check()                                                    # 다시 해도 이미 끝낸 건 안 물어봄
    assert r2["done"] == 0 and r2["checked"] == 3


def test_expired_token_is_dropped(tmp_path):
    st, sec, lw, ids = setup(tmp_path, FakeMoodle(bad_token=True))
    sec.set(TOKEN_SECRET, "old")
    r = lw.check()
    assert r["done"] == 0 and TOKEN_SECRET not in sec.d and "다시 연결" in r["note"]


def test_client_is_read_only_and_flattens():
    assert flatten({"events": {"eventids": [3, 4]}, "options": {"userevents": False}}) == \
        [("events[eventids][0]", "3"), ("events[eventids][1]", "4"), ("options[userevents]", "0")]
    c = MoodleClient("https://learn.example.ac.kr")
    with pytest.raises(ValueError):
        c.call("t", "mod_assign_save_submission")                     # 바꾸는 함수는 못 부름
    with pytest.raises(ValueError):
        MoodleClient("http://learn.example.ac.kr")


def test_settings_login_flow(tmp_path):
    m = FakeMoodle()
    sec = MemSecrets()
    clock = FakeClock(); clock.t = ts(2026, 12, 2, 10)
    holder = {}
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=clock, background=False, secrets=sec,
                     lms_submissions=None)
    lw = LmsSubmissions(app.state.store, clock, sec, client_for=lambda base: m)
    app2 = create_app(str(tmp_path / "b"), fetcher=FakeFetcher(), clock=clock, background=False, secrets=sec, lms_submissions=lw)
    with TestClient(app2, base_url="http://127.0.0.1:8765") as c:
        assert "LMS 아이디" in c.get("/").text
        h = c.post("/api/lms/login", data={"username": "20231234", "password": "틀린비번"}).text
        assert "맞지 않아요" in h and 'type="password"' in h
        h = c.post("/api/lms/login", data={"username": "20231234", "password": "맞는비번"}).text
        assert "제출 확인 켜짐" in h and sec.d.get(TOKEN_SECRET) == "tok-abc"
        assert "제출 확인 켜짐" in c.post("/api/lms/check").text
        assert "LMS 아이디" in c.post("/api/lms/logout").text and TOKEN_SECRET not in sec.d
