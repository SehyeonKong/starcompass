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
