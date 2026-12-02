"""비공개로 넣기 마무리(D23): 넣기 칸 자물쇠, 나중에 비공개로 바꾸면 Claude 결과 지움, 풀면 다시 정리."""
from fastapi.testclient import TestClient

from starcompass.adapters.claude_enricher import ClaudeEnricher
from starcompass.enrich_spec import Spec
from starcompass.outbound import Outbound, PrivateLeak
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher
from tests.test_enrich import GOLDEN, FakeRunner


def test_make_private_later_and_back(tmp_path):
    hold = {}
    runner = FakeRunner(GOLDEN)
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False,
                     enricher=ClaudeEnricher(runner, lambda: Spec(hold["st"].pairs(), [])))
    hold["st"] = st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert 'id="lock"' in c.get("/").text
        iid = c.post("/api/text", data={"text": "연봉 협상 메모 정리\n올해 희망 연봉과 근거"}).json()["id"]
        before = st.get(iid)
        assert before["model"] == "claude-haiku" and before["phrases"]
        d = c.post(f"/items/{iid}/private", data={"on": 1}).text
        it = st.get(iid)
        assert it["private"] and it["model"] == "private" and not it["phrases"] and not it["summary"] and it["ai_state"] == "skipped"
        assert it["sub_id"] == before["sub_id"] and "비공개 풀기" in d                     # 분류는 그 자리
        try:
            Outbound(st).clean("연봉 협상 메모 정리 알려줘")
            leaked = True
        except PrivateLeak:
            leaked = False
        assert not leaked                                                              # 이제 Claude로 못 나감
        n = len(runner.calls)
        c.post(f"/items/{iid}/private", data={"on": 0})
        it = st.get(iid)
        assert not it["private"] and it["model"] == "claude-haiku" and len(runner.calls) == n + 1   # 풀면 다시 정리
        assert {o["kind"] for o in st.ops(item_id=iid)} >= {"item_private", "item_public"}


def test_locked_text_saved_private(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "비밀 메모", "private": 1}).json()["id"]
        assert app.state.store.get(iid)["private"]
