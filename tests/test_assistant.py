"""비서: 마감 알림 · 아침 브리핑 · 주간 회고 · 마감 준비 · 비서 창. 실제 Claude·맥 알림은 부르지 않고 가짜로."""
from datetime import datetime

from fastapi.testclient import TestClient

from starcompass.assistant import Briefing, Chat, DeadlineAlerts, Prep, plain_title, stage_times, trim_brief
from starcompass.ports import AnswerError
from starcompass.services import Ask, Search
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def ts(*a):
    return datetime(*a).timestamp()


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def notify(self, title, body, subtitle=""):
        self.sent.append((title, subtitle, body))


class FakeAnswerer:
    def __init__(self, reply="오늘은 네트워크 과제가 가장 급해요.\n- D-2 과제", fail=None):
        self.reply, self.fail, self.calls = reply, fail, []

    def answer(self, system, prompt, on_text):
        self.calls.append((system, prompt))
        if self.fail:
            raise AnswerError(self.fail)
        on_text(self.reply)
        return self.reply


def deadline(store, title, due, note=""):
    return store.add_event(title, due, due + 60, False, due - 10 * 86400, note=note, kind="deadline", provider="lms")


def test_stage_times():
    due = ts(2026, 11, 29, 23, 59)
    assert [k for k, _ in stage_times(due)] == ["d3", "d1", "h3"]
    assert dict(stage_times(due))["d3"] == ts(2026, 11, 26, 9) and dict(stage_times(due))["h3"] == ts(2026, 11, 29, 20, 59)


def test_alerts_fire_once_per_stage(env):
    clock, store, nf = env["clock"], env["store"], FakeNotifier()
    eid = deadline(store, "과제 (13주차) 마감 · 네트워크프로그래밍", ts(2026, 11, 29, 23, 59))
    far = deadline(store, "다음 주 과제 마감", ts(2026, 12, 5, 23, 59))
    al = DeadlineAlerts(store, clock, nf)
    clock.t = ts(2026, 11, 26, 8, 0)
    assert al.tick() == [] and nf.sent == []                        # 9시 전엔 아직
    clock.t = ts(2026, 11, 27, 10, 0)                               # 서버가 26일엔 꺼져 있었음 → 가장 최근 단계 하나만
    fired = al.tick()
    assert [e["id"] for e in fired] == [eid] and fired[0]["stage"] == "d3"
    assert "D-2" in nf.sent[-1][1] and "네트워크" in nf.sent[-1][1]
    assert al.tick() == []                                          # 같은 알림은 한 번만
    clock.t = ts(2026, 11, 28, 9, 1)
    assert al.tick()[0]["stage"] == "d1" and "D-1" in nf.sent[-1][1]
    clock.t = ts(2026, 11, 29, 21, 0)
    assert al.tick()[0]["stage"] == "h3" and "3시간 안" in nf.sent[-1][1]
    assert len(nf.sent) == 3


def test_alerts_group_several(env):
    clock, store, nf = env["clock"], env["store"], FakeNotifier()
    for i in range(3):
        deadline(store, f"과제{i} 마감", ts(2026, 11, 28, 23, 59))
    clock.t = ts(2026, 11, 27, 9, 30)
    assert len(DeadlineAlerts(store, clock, nf).tick()) == 3
    assert len(nf.sent) == 1 and nf.sent[0][1] == "마감 3개가 다가와요" and nf.sent[0][2].count("D-1") == 3


def test_done_deadline_is_quiet(env):
    clock, store, nf = env["clock"], env["store"], FakeNotifier()
    eid = deadline(store, "끝낸 과제 마감", ts(2026, 11, 28, 23, 59))
    with store.conn() as db:
        db.execute("UPDATE events SET done_at = ? WHERE id = ?", (ts(2026, 11, 26), eid))
    clock.t = ts(2026, 11, 27, 9, 30)
    assert DeadlineAlerts(store, clock, nf).tick() == [] and nf.sent == []


def test_morning_brief_with_claude_and_fallback(env):
    clock, store, ing = env["clock"], env["store"], env["ingest"]
    clock.t = ts(2026, 11, 26, 8, 5)
    deadline(store, "과제 (13주차) 마감 · 네트워크프로그래밍", ts(2026, 11, 28, 23, 59), note="소켓 서버 구현")
    ing.add_text("합주 셋리스트 정리\n밴드 공연 순서", as_note=True)
    ing.add_text("비밀 일기: 아무도 보면 안 됨", as_note=True, private=True)
    fake, nf = FakeAnswerer(), FakeNotifier()
    b = Briefing(store, clock, fake, nf)
    assert b.visible("morning") and not b.visible("weekly")
    b.start("morning", lambda fn, *a: fn(*a), notify=True)
    got = b.get("morning")
    assert got["status"] == "done" and got["ai"] and got["text"].startswith("오늘은")
    prompt = fake.calls[-1][1]
    assert "D-2" in prompt and "합주 셋리스트" in prompt and "비밀 일기" not in prompt
    assert "소켓 서버 구현" not in prompt                            # 마감 설명(세부)은 브리핑에 안 넣음
    assert nf.sent and nf.sent[0][0].endswith("아침 브리핑") and "3일 안 1" in nf.sent[0][1] and nf.sent[0][2].startswith("오늘은")
    b.start("morning", lambda fn, *a: fn(*a))                       # 이미 있으면 다시 안 만듦
    assert len(fake.calls) == 1
    b2 = Briefing(store, clock, FakeAnswerer(fail="구독 로그인 필요"))
    b2.start("morning", lambda fn, *a: fn(*a), force=True)
    fb = b2.get("morning")
    assert fb["status"] == "done" and not fb["ai"] and "3일 안에 마감 1개" in fb["text"]


def test_brief_kept_short(env):
    clock, store = env["clock"], env["store"]
    clock.t = ts(2026, 11, 29, 20, 10)
    long = "한 문장 요약.\n## 이번 주\n" + "\n".join(f"- 이번 {i}" for i in range(6)) + "\n## 다음 주\n" + "\n".join(f"- 다음 {i}" for i in range(5))
    b = Briefing(store, clock, FakeAnswerer(long))
    b.start("weekly", lambda fn, *a: fn(*a))
    text = b.get("weekly")["text"]
    assert text.startswith("한 문장 요약.") and "## 다음 주" in text
    assert "- 이번 2" in text and "- 이번 3" not in text and "- 다음 2" in text and "- 다음 3" not in text
    assert trim_brief("첫 줄\n- a\n- b\n- c\n- d\n- e") == "첫 줄\n- a\n- b\n- c"
    for i in range(6):
        deadline(store, f"과제{i} 마감", ts(2026, 11, 30, 10 + i, 0))
    fb = Briefing(store, clock, FakeAnswerer(fail="꺼짐"))
    clock.t = ts(2026, 11, 30, 8)
    fb.start("morning", lambda fn, *a: fn(*a))
    assert sum(1 for ln in fb.get("morning")["text"].splitlines() if ln.startswith("- ")) == 3


def test_weekly_review_window_and_facts(env):
    clock, store = env["clock"], env["store"]
    clock.t = ts(2026, 11, 29, 20, 10)                              # 일요일 저녁
    done = deadline(store, "끝낸 과제 마감", ts(2026, 11, 25, 23, 59))
    with store.conn() as db:
        db.execute("UPDATE events SET done_at = ? WHERE id = ?", (ts(2026, 11, 25, 20), done))
    deadline(store, "다음 주 퀴즈 마감", ts(2026, 12, 3, 23, 59))
    fake = FakeAnswerer("이번 주는 과제를 하나 끝냈어요.")
    b = Briefing(store, clock, fake)
    assert b.visible("weekly")
    b.start("weekly", lambda fn, *a: fn(*a))
    assert b.get("weekly")["counts"]["done"] == 1 and b.get("weekly")["counts"]["next"] == 1
    assert "다음 주 퀴즈" in fake.calls[-1][1]
    clock.t = ts(2026, 11, 30, 9)                                   # 월요일에도 같은 회고
    assert b.get("weekly")["text"].startswith("이번 주는")


def test_prep_plan_and_todos(env):
    clock, store, ing = env["clock"], env["store"], env["ingest"]
    clock.t = ts(2026, 11, 26, 10)
    ing.add_text("네트워크 프로그래밍 13주차 소켓 정리\nselect로 멀티플렉싱", as_note=True)
    eid = deadline(store, "과제 (13주차) 마감 · 네트워크프로그래밍", ts(2026, 11, 29, 23, 59), note="에코 서버를 select로 구현")
    plan = "11월 29일까지 select 에코 서버를 내요.\n## 할 일\n- 11월 27일: 예제 코드 읽기\n- 11월 28일: 구현하고 시험\n- 12월 2일: 너무 늦은 것\n## 쓸 자료\n- [1]"
    fake = FakeAnswerer(plan)
    p = Prep(store, clock, Ask(store, Search(store), fake, clock))
    p.start(eid, lambda fn, *a: fn(*a))
    got = p.get(eid)
    assert got["status"] == "done" and got["docs"] and "에코 서버를 select로 구현" in fake.calls[-1][1]
    todos = p.todos(eid)
    assert [t["day"] for t in todos] == ["2026-11-27", "2026-11-28"]   # 마감 뒤 날짜는 빼고
    assert p.propose(eid) == 2 and p.propose(eid) == 0                 # 확인 탭 제안, 두 번 올리지 않음
    assert plain_title("과제 (13주차) 마감 · 네트워크프로그래밍") == "과제 13주차 네트워크프로그래밍"


def test_chat_keeps_history(env):
    clock, store = env["clock"], env["store"]
    fake = FakeAnswerer("네트워크 과제부터 하세요.")
    ask = Ask(store, Search(store), fake, clock)
    chat = Chat(store, clock, ask)
    chat.start("오늘 뭐부터 하면 돼?", lambda fn, jid: fn(jid))
    assert [m["role"] for m in chat.history()] == ["user", "assistant"]
    chat.start("그건 언제까지야?", lambda fn, jid: fn(jid))
    assert "나: 오늘 뭐부터 하면 돼?" in fake.calls[-1][1] and "비서: 네트워크 과제부터" in fake.calls[-1][1]
    chat.clear()
    assert chat.history() == []


def test_assistant_pages(tmp_path):
    fake, nf = FakeAnswerer(), FakeNotifier()
    clock = FakeClock(ts(2026, 11, 26, 9, 30))
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=clock, background=False, answerer=fake, notifier=nf)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        store = app.state.store
        eid = deadline(store, "과제 마감", ts(2026, 11, 28, 23, 59))
        assert "오늘" in c.get("/f/brief").text and "오늘은 네트워크" in c.get("/f/brief").text
        assert "Claude에게 계획 받기" in c.get(f"/f/prep/{eid}").text
        assert "준비 계획" in c.post(f"/api/prep/{eid}").text
        turn = c.post("/f/chat", data={"q": "오늘 뭐부터?"}).text
        assert "msg me" in turn and "오늘 뭐부터?" in turn
        assert "오늘 뭐부터?" in c.get("/f/chat").text
        app.state.tick()
        assert nf.sent and any("마감" in s[0] for s in nf.sent)       # 1분마다 도는 일: 알림
        page = c.get("/").text
        assert 'id="assist-btn"' not in page and 'id="brief"' in page   # 비서 버튼은 뺌(12/04, 검색창 묻기로 충분)


def test_done_events_are_marked_for_claude(env):
    clock, store = env["clock"], env["store"]
    clock.t = ts(2026, 11, 26, 20)
    eid = deadline(store, "홈페이지입문 과제3 마감", ts(2026, 11, 26, 23, 59))
    with store.conn() as db:
        db.execute("UPDATE events SET done_at = ? WHERE id = ?", (ts(2026, 11, 25), eid))
    fake = FakeAnswerer("오늘 급한 건 없어요.")
    chat = Chat(store, clock, Ask(store, Search(store), fake, clock))
    chat.start("오늘 뭐부터 하면 돼?", lambda fn, jid: fn(jid))
    assert '상태="끝냄"' in fake.calls[-1][1] and "이미 끝낸 것" in fake.calls[-1][0]


def test_interrupted_brief_is_made_again(tmp_path):
    """만드는 도중 서버가 꺼져 'run'이 남으면: 켤 때 지우고 다시 만듦. 켠 채 멈춘 것도 15분 지나면 다시."""
    import json as _json
    from starcompass.assistant import reset_interrupted
    clock, ans = FakeClock(ts(2026, 11, 30, 9, 0)), FakeAnswerer()
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=clock, background=False, answerer=ans, notifier=FakeNotifier())
    store = app.state.store
    key = "brief:morning:2026-11-30"
    store.set_setting(key, _json.dumps(dict(status="run", text="", at=clock.now() - 3600, kind="morning")))
    store.set_setting("prep:7", _json.dumps(dict(status="run", text="", at=clock.now() - 60)))
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:     # 켜기(lifespan) → 끊긴 것 지움
        assert store.get_setting("prep:7") is None
        assert "정리하는 중" not in c.get("/f/brief").text
    assert _json.loads(store.get_setting(key))["status"] == "done" and ans.calls

    # 켠 채로 멈춘 'run': 15분 안이면 기다리고, 넘으면 1분 작업이 다시 만듦
    b = Briefing(store, clock, ans, FakeNotifier())
    store.set_setting(key, _json.dumps(dict(status="run", text="", at=clock.now() - 60, kind="morning")))
    assert not b.needs("morning") and b.start("morning", lambda fn, *a: fn(*a))["status"] == "run"
    clock.t += 20 * 60
    assert b.needs("morning")
    n = len(ans.calls)
    app.state.tick()
    assert _json.loads(store.get_setting(key))["status"] == "done" and len(ans.calls) == n + 1
    assert reset_interrupted(store) == 0


def test_stalled_prep_shows_start_button(tmp_path):
    import json as _json
    clock = FakeClock(ts(2026, 11, 26, 10, 0))
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=clock, background=False, answerer=FakeAnswerer(), notifier=FakeNotifier())
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        eid = deadline(app.state.store, "과제 마감", ts(2026, 11, 29, 23, 59))
        app.state.store.set_setting(f"prep:{eid}", _json.dumps(dict(status="run", text="", at=clock.now() - 60)))
        assert "보는 중" in c.get(f"/f/prep/{eid}").text            # 방금 시작한 것: 기다림
        clock.t += 20 * 60
        assert "Claude에게 계획 받기" in c.get(f"/f/prep/{eid}").text   # 멈춘 것: 다시 받기 버튼
