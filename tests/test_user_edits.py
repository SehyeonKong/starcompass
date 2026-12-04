"""직접 고친 요약·태그는 다시 정리해도 그대로(FR-P2), 고친 기록·되돌리기(FR-E3)."""
from tests.test_enrich import GOLDEN, FakeRunner, make_ingest


def test_user_summary_and_tags_survive_reenrich(env):
    st = env["store"]
    ing = make_ingest(env, FakeRunner(GOLDEN))
    iid = ing.add_text("FastAPI 메모")
    ing.set_summary(iid, "  내가 쓴   요약 ")
    ing.set_tags(iid, ["내 태그", "fast api", ""])
    st.set_state(iid, 1.0, ai_state="pending")
    ing.process(iid)                                                     # 다시 정리
    it = st.get(iid)
    assert it["summary"] == "내가 쓴 요약" and it["tags"] == ["내 태그", "Fast API"]   # 기존 태그 모양으로
    assert it["model"] == "claude-haiku" and it["phrases"]              # 나머지는 새 결과
    op = next(o for o in st.ops(item_id=iid) if o["kind"] == "item_tags")
    st.revert(op["id"], 5)
    assert st.get(iid)["tags"] == ["Fast API", "백그라운드 작업", "파이썬"]


def test_drawer_shows_claude_result_and_edits(tmp_path):
    from fastapi.testclient import TestClient
    from starcompass.adapters.claude_enricher import ClaudeEnricher
    from starcompass.enrich_spec import Spec
    from starcompass.web.app import create_app
    from tests.conftest import FakeClock, FakeFetcher
    hold = {}
    stale = dict(GOLDEN, stale="2024년 가격 기준")
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False,
                     enricher=ClaudeEnricher(FakeRunner(stale), lambda: Spec(hold["st"].pairs(), [])))
    hold["st"] = st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "FastAPI 백그라운드 작업 메모"}).json()["id"]
        d = c.get(f"/f/item/{iid}").text
        assert "튜토리얼" in d and "찾을 말" in d and "BackgroundTasks" in d and "Claude가 정리" in d
        assert GOLDEN["summary_short"] in d and "요청 처리 뒤에" not in d   # 12/04: 자료 창엔 한 줄만(3~5줄은 안 보임)
        assert "오래된 정보일 수 있어요 · 2024년 가격 기준" in d
        d = c.post(f"/items/{iid}/fresh").text
        assert "오래된 정보일 수 있어요" not in d
        d = c.post(f"/items/{iid}/tags", data={"tags": "#합주, 메모,  "}).text
        assert st.get(iid)["tags"] == ["합주", "메모"] and 'value="합주, 메모"' in d
        c.post(f"/items/{iid}/summary", data={"body": "내 요약"})
        assert st.get(iid)["summary"] == "내 요약"
        assert {o["kind"] for o in st.ops(item_id=iid)} >= {"item_fresh", "item_tags", "item_summary"}
