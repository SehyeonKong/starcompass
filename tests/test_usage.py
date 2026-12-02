"""Claude 아껴 쓰기: 예산(AI-15)·내 Claude Code 쓰는 중이면 양보(AI-16)·버전 확인(AI-17)."""
from fastapi.testclient import TestClient

from starcompass.usage import QUIET_AFTER, Budget, ClaudeActivity, VersionCheck, _cpu_seconds, is_claude, make_hold
from starcompass.web.app import create_app
from starcompass.workqueue import P_IMPORT, P_NEW, P_REDO, P_RETRY
from tests.conftest import FakeClock, FakeFetcher


def test_budget_counts_bg_calls_in_5h(env):
    st, clock = env["store"], env["clock"]
    st.set_setting("ai_budget_5h", "3")
    b = Budget(st, clock)
    for _ in range(2):
        st.record_ai_call(clock.now() - 60, "enrich")
    st.record_ai_call(clock.now() - 6 * 3600, "enrich")                  # 5시간 밖
    st.record_ai_call(clock.now() - 60, "rerank", lane="search")         # 검색 줄은 안 셈
    assert (b.used(), b.left()) == (2, 1)
    st.record_ai_call(clock.now(), "enrich")
    hold = make_hold(b, None)
    assert hold(P_NEW) is None and hold(P_RETRY) is None                  # 방금 저장한 건 예산과 상관없이
    assert "예산" in hold(P_REDO) and "예산" in hold(P_IMPORT)


def test_cpu_time_parse_and_claude_names():
    assert _cpu_seconds("0:01.50") == 1.5 and _cpu_seconds("1:02:03.00") == 3723 and _cpu_seconds("2-00:00:01") == 172801
    assert is_claude("/Users/x/.local/share/claude/versions/2.1.333 --resume") and is_claude("claude")
    assert not is_claude("/usr/bin/python claude_notes.py") and not is_claude("Claude.app/Contents/MacOS/Claude")


def test_activity_only_busy_when_working_and_not_my_children():
    t = [1000.0]
    rows = [[(500, 1, 10.0, "/Users/x/.local/bin/claude"), (900, 1, 0.5, "python -m starcompass"), (901, 900, 1.0, "claude -p --model haiku")]]
    a = ClaudeActivity(ps=lambda: rows[0], now=lambda: t[0], me=900)
    assert not a.busy()                                                  # 처음 본 것: 비교할 게 없음
    t[0] += 31
    rows[0] = [(500, 1, 10.2, "claude"), (900, 1, 0.5, "python"), (901, 900, 30.0, "claude -p")]   # 내 자식만 바쁨
    assert not a.busy()                                                  # 창만 열린 내 Claude Code는 쓰는 중 아님
    t[0] += 31
    rows[0] = [(500, 1, 14.0, "claude"), (900, 1, 0.5, "python")]
    assert a.busy()                                                      # 30초 사이 CPU 3.8초 → 쓰는 중
    t[0] += QUIET_AFTER - 10
    assert a.busy()
    t[0] += 20
    rows[0] = [(500, 1, 14.0, "claude")]
    assert not a.busy()                                                  # 5분 조용 → 다시


def test_activity_yields_low_priority_only(env):
    class Busy:
        def busy(self):
            return True
    hold = make_hold(Budget(env["store"], env["clock"]), Busy())
    assert hold(P_NEW) is None and "양보" in hold(P_REDO)


def test_version_check_blocks_until_probe_passes(env):
    st = env["store"]
    v, ok = ["2.1.333"], [False]

    def probe():
        if not ok[0]:
            raise RuntimeError("Invalid API key · Please run /login")
    vc = VersionCheck(st, lambda: v[0], probe)
    assert vc.run() == "확인 실패" and "로그인" in vc.problem()
    hold = make_hold(Budget(st, env["clock"]), None, vc.problem)
    assert hold(P_NEW) and "확인 실패" in hold(P_NEW)                      # 모든 정리를 멈춤
    ok[0] = True
    assert vc.run() == "2.1.333 확인 통과" and vc.problem() is None and hold(P_NEW) is None
    calls = []
    VersionCheck(st, lambda: v[0], lambda: calls.append(1)).run()
    assert not calls                                                     # 같은 버전은 다시 안 부름
    v[0] = "2.1.334"
    VersionCheck(st, lambda: v[0], lambda: calls.append(1)).run()
    assert calls == [1]


def test_gear_shows_claude_row_with_budget(tmp_path):
    from starcompass.adapters.claude_enricher import ClaudeEnricher
    from starcompass.enrich_spec import Spec
    from tests.test_enrich import GOLDEN, FakeRunner
    from starcompass.adapters.rule_enricher import RuleEnricher
    st_holder = {}
    enr = ClaudeEnricher(FakeRunner(GOLDEN), lambda: Spec(st_holder["st"].pairs(), []))
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False, enricher=enr)
    st_holder["st"] = app.state.store
    assert app.state.ingest.fallback.__class__ is RuleEnricher
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        html = c.get("/f/jobs").text
        assert "Claude 정리" in html and "100/100번 남음" in html


def test_usage_fragment_counts_and_pause(tmp_path):
    class Ans:
        def answer(self, system, prompt, on_text):
            return "답"
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False, answerer=Ans())
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        st.record_ai_call(app.state.ingest.clock.now(), "enrich")
        st.record_ai_call(app.state.ingest.clock.now(), "search", lane="search")
        c.post("/api/text", data={"text": "합주 메모"})
        jid = c.post("/api/ask", data={"q": "합주 메모 정리해줘", "force": 1}).json()["id"]
        c.get(f"/f/answer/{jid}")
        html = c.get("/f/usage").text
        assert "오늘 Claude <span class=\"num\">3</span>번" in html and "정리 1 · 검색 1 · 답 1" in html
        assert "Claude 사용량" in c.get("/").text


def test_model_per_task_in_settings(tmp_path):
    """FR-M5: ⚙에서 작업별 Claude 모델 — 저장되고, 다시 켜지 않아도 정리기·답하기에 바로, 고를 수 없는 값은 400."""
    from fastapi.testclient import TestClient

    from starcompass.adapters.claude_enricher import ClaudeEnricher
    from starcompass.enrich_spec import Spec
    from starcompass.web.app import create_app
    from tests.conftest import FakeClock, FakeFetcher
    from tests.test_enrich import GOLDEN, FakeRunner

    class Ans:
        model = None

        def answer(self, system, prompt, on_text):
            return "답"
    ans, runner = Ans(), FakeRunner(GOLDEN)
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False, answerer=ans,
                     enricher=ClaudeEnricher(runner, lambda: Spec([], [])))
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        html = c.get("/f/usage").text
        assert "뜻으로 찾기" in html and "답·비서" in html and html.count('aria-pressed="true"') == 3
        html = c.post("/api/settings/model", data={"task": "enrich", "model": "sonnet"}).text
        assert st.get_setting("ai_model_enrich") == "sonnet" and app.state.ingest.enricher.model == "sonnet"
        assert 'aria-pressed="true" hx-post="/api/settings/model" hx-vals=\'{"task": "enrich", "model": "sonnet"}\'' in html
        c.post("/api/settings/model", data={"task": "answer", "model": "opus"})
        assert ans.model == "opus"
        c.post("/api/settings/model", data={"task": "answer", "model": ""})
        assert ans.model is None and st.get_setting("ai_model_answer") == ""
        assert c.post("/api/settings/model", data={"task": "enrich", "model": "opus"}).status_code == 400
        assert c.post("/api/settings/model", data={"task": "x", "model": "haiku"}).status_code == 400
