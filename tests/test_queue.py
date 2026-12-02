"""정리 작업 큐(FR-P6): 우선순위·멈춤·한도 쉬기·다시 해 보기."""
from fastapi.testclient import TestClient

from starcompass.adapters.claude_enricher import ClaudeEnricher
from starcompass.adapters.rule_enricher import RuleEnricher
from starcompass.enrich_spec import Spec
from starcompass.ports import LLMError, RateLimited
from starcompass.services import Ingest
from starcompass.web.app import create_app
from starcompass.workqueue import P_IMPORT, P_NEW, P_REDO, P_RETRY, REST, WorkQueue
from tests.conftest import FakeClock, FakeFetcher
from tests.test_enrich import GOLDEN, FakeRunner


class Rec:
    def __init__(self, store, raise_on=None):
        self.calls, self.store, self.raise_on = [], store, raise_on or {}

    def __call__(self, iid, ai=True):
        self.calls.append((iid, ai))
        if iid in self.raise_on:
            raise self.raise_on.pop(iid)


def test_priority_order_and_dedupe(env):
    rec = Rec(env["store"])
    q = WorkQueue(env["store"], env["clock"], rec)
    q.put(1, P_IMPORT); q.put(2, P_NEW); q.put(3, P_RETRY); q.put(1, P_NEW)      # 1은 우선순위가 올라감
    q.drain()
    assert [c[0] for c in rec.calls] == [2, 1, 3] and all(ai for _, ai in rec.calls)


def test_pause_keeps_saving_and_resume_runs_ai(env):
    st, ing = env["store"], env["ingest"]
    ing.run = lambda fn, iid: None                                                  # 큐로만
    q = WorkQueue(st, env["clock"], ing.process)
    iid = ing.add_text("합주 셋리스트\n리허설 7시")
    q.pause(True)
    q.put(iid); q.drain()
    it = st.get(iid)
    assert it["ai_state"] == "pending" and it["index_state"] == "done" and q.status()["waiting"] == 1 and q.status()["hold"] == "멈춤"
    q.pause(False)                                                                  # 재개 → 기다리던 자료 다시
    q.drain()
    assert st.get(iid)["ai_state"] == "done" and q.status()["waiting"] == 0


def test_rate_limit_rests_queue_then_continues(env):
    st, clock = env["store"], env["clock"]
    runner = FakeRunner(RateLimited("usage limit reached"), GOLDEN)
    ing = Ingest(st, env["fetcher"], env["ingest"].extractor, ClaudeEnricher(runner, lambda: Spec(st.pairs(), [])), clock,
                 str(env["tmp"] / "f"), fallback=RuleEnricher())
    ing.run = lambda fn, iid: None
    q = WorkQueue(st, clock, ing.process)
    a, b = ing.add_text("메모 하나"), ing.add_text("메모 둘")
    q.put(a); q.put(b)
    q.step()                                                                        # a: 한도 → 큐가 쉼
    assert q.rest_until == clock.now() + REST and q.status()["hold"] == "한도로 쉬는 중"
    q.step()                                                                        # b: 쉬는 중이라 AI 없이 색인만
    assert st.get(b)["ai_state"] == "pending" and st.get(b)["index_state"] == "done" and len(runner.calls) == 1
    assert q.release() == 0
    clock.t += REST + 1
    assert q.release() == 2
    q.drain()
    assert st.get(a)["ai_state"] == "done" and st.get(b)["ai_state"] == "done" and st.get(a)["model"] == "claude-haiku"


def test_hold_only_low_priority(env):
    rec = Rec(env["store"])
    q = WorkQueue(env["store"], env["clock"], rec, hold=lambda p: "예산" if p >= P_REDO else None)
    q.put(1, P_NEW); q.put(2, P_REDO)
    q.drain()
    assert rec.calls == [(1, True), (2, False)]


def test_failed_enrich_retried_with_backoff(env):
    st, clock = env["store"], env["clock"]
    runner = FakeRunner(LLMError("멈춤"), GOLDEN)
    ing = Ingest(st, env["fetcher"], env["ingest"].extractor, ClaudeEnricher(runner, lambda: Spec(st.pairs(), [])), clock,
                 str(env["tmp"] / "f"), fallback=RuleEnricher())
    q = WorkQueue(st, clock, ing.process)
    ing.run = lambda fn, iid: q.put(iid)
    iid = ing.add_text("메모")
    q.drain()
    it = st.get(iid)
    assert it["ai_state"] == "failed" and "Claude 정리 실패" in it["error"]
    assert q.retry_failed() == 0                                                    # 10분 전엔 안 함
    clock.t += 601
    assert q.retry_failed() == 1
    q.drain()
    it = st.get(iid)
    assert it["ai_state"] == "done" and it["error"] is None and it["model"] == "claude-haiku"


def test_other_errors_marked_failed_and_queue_continues(env):
    marked = []
    rec = Rec(env["store"], raise_on={1: ValueError("x")})
    q = WorkQueue(env["store"], env["clock"], rec, on_fail=lambda iid, e: marked.append(iid))
    q.put(1); q.put(2)
    q.drain()
    assert marked == [1] and [c[0] for c in rec.calls] == [1, 2]


def test_queue_api(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert c.get("/api/queue").json()["paused"] is False
        assert c.post("/api/queue/pause", data={"on": 1}).json()["paused"] is True
        assert c.post("/api/queue/pause", data={"on": 0}).json()["paused"] is False


def test_redo_rule_items_low_priority(env):
    st, clock = env["store"], env["clock"]
    ids = [env["ingest"].add_text(f"합주 메모 {i}") for i in range(3)]
    priv = env["ingest"].add_text("비공개 메모", private=True)
    rec = Rec(st)
    q = WorkQueue(st, clock, rec)
    assert q.redo_rule_items() == 3 and priv not in q._best and all(q._best[i] == P_REDO for i in ids)
    assert st.get(ids[0])["ai_state"] == "pending"


def test_restart_keeps_redo_low_priority(tmp_path):
    """다시 켤 때: 예전 자료 다시 정리(정리 결과가 이미 있음)는 낮은 우선순위로 → 예산·양보를 지킴."""
    from starcompass.web.app import create_app
    from starcompass.workqueue import P_REDO as REDO
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765"):
        old = app.state.ingest.add_text("예전 메모")
    st.set_state(old, 1.0, ai_state="pending")
    app2 = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=True, quiet=True,
                      enricher=__import__("starcompass.adapters.rule_enricher", fromlist=["RuleEnricher"]).RuleEnricher())
    q = app2.state.queue
    q.run_forever = lambda stop, tick=60: None                     # 뒤 일꾼은 안 돌림(넣기만 봄)
    with TestClient(app2, base_url="http://127.0.0.1:8765"):
        assert q._best.get(old) == REDO
