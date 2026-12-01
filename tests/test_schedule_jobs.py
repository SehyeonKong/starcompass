"""예약 작업 표(FR-M8, SRS §6.15): 놓친 일은 한 번씩만, 늦으면 건너뜀, 잠자기 뒤 따라잡기."""
from datetime import datetime

from fastapi.testclient import TestClient

from starcompass.scheduler import Job, Scheduler
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def ts(*a):
    return datetime(*a).timestamp()


def make(env, **kw):
    calls = []
    job = Job("brief_morning", "아침 브리핑", lambda: calls.append(env["clock"].now()) or "만듦", at=(8, 0), late=4 * 3600, **kw)
    return Scheduler(env["store"], env["clock"], [job]), calls


def test_daily_job_runs_once_per_day(env):
    clock = env["clock"]
    clock.t = ts(2026, 12, 1, 7, 59)
    s, calls = make(env)
    s.tick()
    assert not calls                                                  # 오늘 8시 전: 어제 slot은 12시 넘어서 건너뜀
    assert env["store"].run_at("brief_morning", "2026-11-30T08:00")["status"] == "skipped"
    clock.t = ts(2026, 12, 1, 8, 0)
    s.tick(); clock.t += 60; s.tick()
    assert len(calls) == 1                                            # 한 번만


def test_missed_while_asleep_caught_up_once_or_skipped(env):
    clock = env["clock"]
    clock.t = ts(2026, 12, 1, 6, 0)
    s, calls = make(env)
    s.tick()
    clock.t = ts(2026, 12, 3, 9, 30)                                  # 이틀 넘게 잠들었다 깨어남(9:30)
    s.tick()
    assert len(calls) == 1                                            # 밀린 날 수만큼 되풀이하지 않음, 오늘 것만
    assert env["store"].last_run("wake")["note"].startswith("약 2일")
    clock.t = ts(2026, 12, 4, 13, 0)                                  # 12시 넘어 깨면 건너뜀
    s.tick()
    assert len(calls) == 1 and env["store"].run_at("brief_morning", "2026-12-04T08:00")["status"] == "skipped"


def test_again_reruns_stalled_slot_inside_window(env):
    clock = env["clock"]
    clock.t = ts(2026, 12, 1, 8, 5)
    stalled = {"v": False}
    s, calls = make(env, again=lambda: stalled["v"])
    s.tick(); clock.t += 60; s.tick()
    assert len(calls) == 1
    stalled["v"] = True                                               # 만들다 멈춤
    clock.t += 60; s.tick()
    assert len(calls) == 2
    clock.t = ts(2026, 12, 1, 12, 30); s.tick()
    assert len(calls) == 2                                            # 한도 넘으면 다시 안 함


def test_weekly_slot(env):
    clock = env["clock"]
    seen = []
    job = Job("brief_weekly", "주간 회고", lambda: seen.append(1) or "만듦", at=(20, 0), weekday=6, late=16 * 3600)
    s = Scheduler(env["store"], clock, [job])
    clock.t = ts(2026, 12, 6, 19, 0)                                  # 토요일 19시: 지난주 일요일 slot은 너무 늦음
    s.tick()
    assert not seen
    clock.t = ts(2026, 12, 7, 11, 0)                                  # 월요일 11시(일요일 20시 놓침) → 따라잡음
    s.tick()
    assert seen == [1] and env["store"].run_at("brief_weekly", "2026-12-06T20:00")["status"] == "ok"


def test_interval_job_records_only_when_it_did_something(env):
    clock = env["clock"]
    due = {"v": False}
    job = Job("lms", "LMS 가져오기", lambda: "과제 3개" if due["v"] else None, every=1800)
    s = Scheduler(env["store"], clock, [job])
    s.tick()
    assert env["store"].last_run("lms") is None
    clock.t += 1800; due["v"] = True; s.tick()
    assert env["store"].last_run("lms")["note"] == "과제 3개"
    clock.t += 60; s.tick()
    assert env["store"].last_run("lms")["started_at"] == clock.t - 60   # 30분 안엔 다시 안 함


def test_failed_job_is_recorded_and_others_continue(env):
    clock = env["clock"]
    ran = []

    def boom():
        raise RuntimeError("터짐")
    s = Scheduler(env["store"], clock, [Job("a", "A", boom, every=60), Job("b", "B", lambda: ran.append(1) or "됨", every=60)])
    s.tick()
    assert env["store"].last_run("a")["status"] == "failed" and ran == [1]


def test_gear_shows_last_runs(tmp_path):
    clock = FakeClock(ts(2026, 12, 1, 9, 0))
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=clock, background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        app.state.tick()
        html = c.get("/f/jobs").text
        assert "아침 브리핑" in html and "매일 8:00" in html and "방금" in html and "주간 회고" in html
        assert "뒤에서 하는 일" in c.get("/").text
