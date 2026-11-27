"""아이폰 달력 맞추기. 실제 맥 캘린더는 부르지 않고 가짜 아이폰 달력으로."""
from datetime import datetime

from fastapi.testclient import TestClient

from starcompass.assistant import DeadlineAlerts
from starcompass.phonecal import PhoneCalendar, alarms_for, day_end, default_skip, occurrence_key
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def ts(*a):
    return datetime(*a).timestamp()


class FakeDevice:
    """아이폰 달력 흉내: 내 달력들(evs) + '스타컴퍼스' 달력(own)."""
    def __init__(self, status="not_determined", grant=True):
        self.st, self.grant, self.requests = status, grant, 0
        self.cals = [dict(id="home", title="집", type="caldav", source="iCloud", writable=True, color="#0A84FF"),
                     dict(id="work", title="일", type="caldav", source="iCloud", writable=True, color="#30D158"),
                     dict(id="bday", title="생일", type="birthday", source="기타", writable=False, color="")]
        self.evs, self.own, self.own_cal, self.n, self.ops = [], {}, None, 0, []

    def status(self):
        return self.st

    def request(self):
        self.requests += 1
        self.st = "full" if self.grant else "denied"
        return self.st

    def calendars(self):
        own = [dict(id=self.own_cal, title="스타컴퍼스", type="caldav", source="iCloud", writable=True, color="")] if self.own_cal else []
        return self.cals + own

    def events(self, a, b, exclude):
        return [e for e in self.evs if e["calendar"] not in exclude and e["start"] < b and e["end"] > a]

    def ensure_calendar(self, title, cid):
        if self.own_cal and cid == self.own_cal:
            return dict(ok=True, id=cid, created=False)
        if not self.own_cal:
            self.n += 1
            self.own_cal, self.own = f"sc{self.n}", {}
        return dict(ok=True, id=self.own_cal, created=True)

    def apply(self, cal_id, ops):
        assert cal_id == self.own_cal
        self.ops.extend(ops)
        out = []
        for op in ops:
            if op["op"] == "delete":
                self.own.pop(op["id"], None)
                out.append(dict(key=op["key"], ok=True))
            elif op["id"] and op["id"] not in self.own:
                out.append(dict(key=op["key"], ok=True, missing=True))
            else:
                self.n += 1
                eid = op["id"] or f"ev{self.n}"
                self.own[eid] = {k: op[k] for k in ("title", "start", "end", "all_day", "notes", "alarms")}
                out.append(dict(key=op["key"], ok=True, id=eid))
        return out


def iev(eid, title, start, end, cal="home", **kw):
    return dict(dict(id=eid, title=title, start=start, end=end, all_day=False, location="", notes="", calendar=cal,
                     calendar_title={"home": "집", "work": "일", "bday": "생일"}[cal], recurring=False, occurrence=start, cancelled=False), **kw)


def make(env, **kw):
    dev = FakeDevice(**kw)
    return PhoneCalendar(env["store"], env["clock"], dev), dev


def icloud(store):
    with store.conn() as db:
        return [dict(r) for r in db.execute("SELECT * FROM events WHERE provider='icloud' AND deleted_at IS NULL ORDER BY start_at")]


def test_helpers():
    assert occurrence_key(dict(id="A", start=5, recurring=False)) == "A"
    assert occurrence_key(dict(id="A", start=5, occurrence=3, recurring=True)) == "A@3"
    assert day_end(ts(2026, 11, 28, 23, 59, 59), True) == ts(2026, 11, 29)
    assert day_end(ts(2026, 11, 28, 15), False) == ts(2026, 11, 28, 15)
    due = dict(kind="deadline", start_at=ts(2026, 11, 29, 23, 59), all_day=0)
    assert alarms_for(due, ts(2026, 11, 26)) == [dict(at=ts(2026, 11, 28, 9)), dict(offset=-3 * 3600)]
    assert alarms_for(due, ts(2026, 11, 29, 21)) == []                       # 지난 알림은 안 넣음
    assert alarms_for(dict(due, done_at=1.0), ts(2026, 11, 26)) == []        # 끝낸 건 알림 없음
    assert alarms_for(dict(kind="event", start_at=1, all_day=0), 0) == []


def test_one_holiday_calendar_by_default():
    cals = [dict(id="g", title="대한민국의 휴일", type="caldav", writable=False), dict(id="home", title="집", type="caldav", writable=True),
            dict(id="a", title="대한민국 공휴일", type="subscription", writable=False)]
    assert default_skip(cals) == ["g"]                                               # 애플 구독 공휴일만 남김
    assert default_skip(cals[:2]) == []


def test_connect_and_read(env):
    env["clock"].t = ts(2026, 11, 27, 10)
    ph, dev = make(env)
    dev.evs = [iev("A", "치과", ts(2026, 11, 28, 14), ts(2026, 11, 28, 15)) | dict(location="강남"),
               iev("B", "보고서 제출", ts(2026, 11, 30, 18), ts(2026, 11, 30, 19), cal="work"),
               iev("C", "엄마 생일", ts(2026, 12, 3), ts(2026, 12, 3, 23, 59, 59), cal="bday", all_day=True) | dict(all_day=True),
               iev("D", "합주", ts(2026, 12, 1, 19), ts(2026, 12, 1, 21)) | dict(recurring=True, occurrence=ts(2026, 12, 1, 19)),
               iev("D", "합주", ts(2026, 12, 8, 19), ts(2026, 12, 8, 21)) | dict(recurring=True, occurrence=ts(2026, 12, 8, 19))]
    st = ph.connect()
    assert dev.requests == 1 and st["on"] and st["status"] == "full"
    got = icloud(env["store"])
    assert [e["title"] for e in got] == ["치과", "보고서 제출", "합주", "합주"]            # 생일 달력은 안 읽음
    assert got[0]["calendar_id"] == "집" and got[0]["location"] == "강남"
    assert got[1]["kind"] == "deadline" and got[0]["kind"] == "event"                # '제출' → 마감(D-day·알림)
    assert [c["title"] for c in st["cals"]] == ["집", "일"]                            # 고르는 목록에 생일·스타컴퍼스 없음


def test_read_follows_iphone(env):
    env["clock"].t = ts(2026, 11, 27, 10)
    ph, dev = make(env, status="full")
    ph._set("on", "1")
    dev.evs = [iev("A", "치과", ts(2026, 11, 28, 14), ts(2026, 11, 28, 15)),
               iev("B", "과제 제출", ts(2026, 11, 29, 18), ts(2026, 11, 29, 19), cal="work")]
    ph.sync()
    b = icloud(env["store"])[1]
    env["store"].update_event(b["id"], 1, done_at=ts(2026, 11, 27, 11))             # 스타컴퍼스에서 끝냄
    dev.evs[0]["title"] = "치과 (옮김)"
    dev.evs[1]["start"] += 3600; dev.evs[1]["end"] += 3600
    ph.sync()
    got = icloud(env["store"])
    assert got[0]["title"] == "치과 (옮김)" and got[1]["done_at"]                       # 고친 건 따라오고, 끝냄은 남음
    dev.evs.pop(0)
    ph.sync()
    assert [e["title"] for e in icloud(env["store"])] == ["과제 제출"]                  # 아이폰에서 지우면 내려감
    ph.set_shown(["home"])                                                           # '일' 달력 숨기기
    ph.sync()
    assert icloud(env["store"]) == []


def test_denied(env):
    ph, dev = make(env, grant=False)
    st = ph.connect()
    assert st["status"] == "denied" and not st["on"]
    assert ph.sync() == dict(skipped=True)


def test_push_local_events(env):
    clock, store = env["clock"], env["store"]
    clock.t = ts(2026, 11, 27, 10)
    ph, dev = make(env, status="full")
    ph._set("on", "1")
    a = store.add_event("합주", ts(2026, 11, 28, 15), ts(2026, 11, 28, 16), False, clock.t)
    d = store.add_event("과제 마감", ts(2026, 11, 29, 23, 59), ts(2026, 11, 30), False, clock.t, kind="deadline")
    old = store.add_event("지난 달 일", ts(2026, 10, 1, 9), ts(2026, 10, 1, 10), False, clock.t)
    r = ph.sync()
    assert r["pushed"] == 2 and len(dev.own) == 2                                     # 오래된 건 새로 안 넣음
    pa = store.get_event(a)["push_id"]
    assert dev.own[pa]["title"] == "합주" and "스타컴퍼스에서 넣음" in dev.own[pa]["notes"] and dev.own[pa]["alarms"] == []
    pd = store.get_event(d)["push_id"]
    assert len(dev.own[pd]["alarms"]) == 2
    n = len(dev.ops)
    ph.sync()
    assert len(dev.ops) == n                                                         # 바뀐 게 없으면 다시 안 보냄
    store.update_event(a, clock.t, title="합주 (홍대)")
    store.update_event(d, clock.t, done_at=clock.t)
    ph.sync()
    assert dev.own[pa]["title"] == "합주 (홍대)" and dev.own[pd]["title"] == "✓ 과제 마감" and dev.own[pd]["alarms"] == []
    store.delete_event(a, clock.t)
    ph.sync()
    assert pa not in dev.own and store.get_event(old)["push_id"] is None
    dev.own.pop(pd)                                                                  # 아이폰에서 지움
    store.update_event(d, clock.t, done_at=None)
    ph.sync()
    assert pd not in dev.own and store.get_event(d)["push_state"] == "gone"          # 다시 만들지 않음
    ph.sync()
    assert not dev.own


def test_lms_needs_approval(env):
    clock, store = env["clock"], env["store"]
    clock.t = ts(2026, 11, 27, 10)
    ph, dev = make(env, status="full")
    ph._set("on", "1"); ph._set("status", "full")
    e1 = store.add_event("13주차 과제 마감", ts(2026, 11, 29, 23, 59), ts(2026, 11, 30), False, clock.t, kind="deadline", provider="lms", external_id="u1")
    e2 = store.add_event("퀴즈 마감", ts(2026, 11, 30, 23, 59), ts(2026, 12, 1), False, clock.t, kind="deadline", provider="lms", external_id="u2")
    ph.sync()
    assert not dev.own                                                               # 승인 전엔 안 넣음
    assert [e["id"] for e in ph.lms_waiting()] == [e1, e2]
    assert ph.decide_lms([e1], True) == 1 and ph.decide_lms([e2], False) == 1
    assert ph.decide_lms([e1], False) == 0                                           # 이미 정한 건 그대로
    ph.sync()
    assert [v["title"] for v in dev.own.values()] == ["13주차 과제 마감"] and ph.lms_waiting() == []
    dev.own_cal = None                                                               # 아이폰에서 '스타컴퍼스' 달력을 통째로 지움
    ph.sync()
    assert [v["title"] for v in dev.own.values()] == ["13주차 과제 마감"]               # 새 달력에 다시(승인은 그대로)
    assert store.get_event(e1)["push_state"] == "push" and store.get_event(e2)["push_state"] == "skip"


def test_push_off_reads_only(env):
    env["clock"].t = ts(2026, 11, 27, 10)
    ph, dev = make(env, status="full")
    ph._set("on", "1")
    ph.set_push(False)
    env["store"].add_event("합주", ts(2026, 11, 28, 15), ts(2026, 11, 28, 16), False, env["clock"].t)
    dev.evs = [iev("A", "치과", ts(2026, 11, 28, 14), ts(2026, 11, 28, 15))]
    ph.sync()
    assert dev.own_cal is None and len(icloud(env["store"])) == 1


def test_alerts_skip_stages_iphone_rings(env):
    from tests.test_assistant import FakeNotifier
    clock, store, nf = env["clock"], env["store"], FakeNotifier()
    eid = store.add_event("과제 마감", ts(2026, 11, 29, 23, 59), ts(2026, 11, 30), False, 0, kind="deadline")
    store.update_event(eid, 0, push_id="ev1")
    al = DeadlineAlerts(store, clock, nf)
    clock.t = ts(2026, 11, 26, 9, 5)
    assert al.tick() and nf.sent                                                     # 3일 전은 스타컴퍼스만 알려 줌
    clock.t = ts(2026, 11, 28, 9, 5)
    assert al.tick() == []                                                           # 하루 전·3시간 전은 아이폰 달력이 알려 줌
    clock.t = ts(2026, 11, 29, 21)
    assert al.tick() == [] and len(nf.sent) == 1


def test_phone_pages(tmp_path):
    clock = FakeClock(ts(2026, 11, 27, 10))
    dev = FakeDevice()
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=clock, background=False, device_calendar=dev)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        store = app.state.store
        assert "아이폰 달력" in c.get("/").text and 'id="phone-connect"' in c.get("/").text
        dev.evs = [iev("A", "치과", ts(2026, 11, 28, 14), ts(2026, 11, 28, 15))]
        lms = store.add_event("과제 마감", ts(2026, 11, 29, 23, 59), ts(2026, 11, 30), False, clock.t, kind="deadline", provider="lms", external_id="u1")
        r = c.post("/api/phone/connect").json()
        assert r["status"] == "full" and r["on"]
        page = c.get("/").text
        assert "집" in page and 'id="phone-sync"' in page                            # 연결되면 고를 달력·지금 맞추기
        review = c.get("/f/review").text
        assert "아이폰 달력에 넣을까요" in review and "과제 마감" in review
        c.post("/phone/lms", data={"ids": str(lms), "ok": "1"})
        assert store.get_event(lms)["push_state"] == "push"
        app.state.phone.sync()
        assert dev.own and "아이폰 달력에 넣을까요" not in c.get("/f/review").text
        ic = icloud(store)[0]
        drawer = c.get(f"/f/event/{ic['id']}").text
        assert "아이폰 달력에서" in drawer and "/delete" not in drawer and 'id="ev-form"' not in drawer   # 아이폰 일정은 보기만
        assert "아이폰" in c.get("/f/cal?ym=2026-11&d=2026-11-28").text
        c.post("/api/phone/cals", data={"shown": ["work"]})
        app.state.phone.sync()
        assert icloud(store) == []
        c.post("/api/phone/off")
        assert not app.state.phone.on()
