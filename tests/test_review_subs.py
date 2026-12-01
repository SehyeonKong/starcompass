"""확인 필요 후보 한 번에 고르기(FR-K5)와 새 소분류 제안(FR-K4)."""
from fastapi.testclient import TestClient

from starcompass.adapters.claude_enricher import ClaudeEnricher
from starcompass.adapters.rule_enricher import RuleEnricher
from starcompass.enrich_spec import Spec
from starcompass.subproposals import QUIET_DAYS, SubProposals
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher
from tests.test_enrich import GOLDEN


class CycleRunner:
    def __init__(self, out):
        self.out = out

    def run_json(self, *a):
        return dict(data=self.out, sec=0.1, usage={}, cost=0)


def app_with(tmp_path, out):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    app.state.ingest.enricher = ClaudeEnricher(CycleRunner(out), lambda: Spec(st.pairs(), st.top_tags()))
    app.state.ingest.fallback = RuleEnricher()
    return app


def test_review_shows_candidates_and_one_click(tmp_path):
    low = dict(GOLDEN, category={"path": "개발 > 서버·DB", "confidence": 0.4, "alternatives": ["개발 > 도구·자동화", "업무 > 회의록"]})
    app = app_with(tmp_path, low)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "애매한 메모"}).json()["id"]
        html = c.get("/f/review").text
        assert html.count('name="pick"') == 3 and "개발 › 도구·자동화" in html
        alt = app.state.store.sub_id("개발", "도구·자동화")
        c.post(f"/review/{iid}", data={"sub_id": app.state.store.get(iid)["sub_id"], "pick": alt})
        it = app.state.store.get(iid)
        assert it["sub_id"] == alt and not it["needs_review"]


def test_new_sub_proposal_after_three_and_approve_moves(tmp_path):
    want = dict(GOLDEN, category={"path": "업무 > 회의록", "confidence": 0.5, "alternatives": []}, new_sub="채용")
    app = app_with(tmp_path, want)
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        ids = [c.post("/api/text", data={"text": f"면접 질문 {i}"}).json()["id"] for i in range(2)]
        assert "새 소분류" not in c.get("/f/review").text                        # 두 개로는 아직
        ids.append(c.post("/api/text", data={"text": "면접 질문 3"}).json()["id"])
        html = c.get("/f/review").text
        assert "업무 › 채용" in html and c.get("/api/counts").json()["check"] >= 4
        pid = st.proposals()[-1]["id"]
        c.post(f"/proposals/{pid}/ok")
        assert all(st.get(i)["sub_name"] == "채용" for i in ids)
        assert any(s["name"] == "채용" for cat in st.tree() for s in cat["subs"] if cat["name"] == "업무")
        op = st.ops(limit=1)[0]
        assert op["kind"] == "proposal_approve" and op["proposal_id"] == pid
        st.revert(op["id"], 10)                                                   # 한 번에 되돌림: 분류도 자료 위치도
        assert all(st.get(i)["sub_name"] != "채용" for i in ids)
        assert not any(s["name"] == "채용" for cat in st.tree() for s in cat["subs"])


def test_dismissed_name_quiet_for_30_days(env):
    st, clock = env["store"], env["clock"]
    sp = SubProposals(st, clock)
    from starcompass.domain import Enrichment
    en = Enrichment("업무", "회의록", 0.5, "s", [], model="claude-haiku", new_sub="채용")
    ids = [env["ingest"].add_text(f"면접 {i}") for i in range(3)]
    for i in ids:
        st.save_enrichment(i, en, clock.now())
    pid = sp.note(ids[-1], en)
    assert pid and len(st.get_proposal(pid)["payload"]["items"]) == 3
    sp.dismiss(pid)
    assert sp.note(ids[-1], en) is None                                           # 거절 → 30일 조용
    clock.t += QUIET_DAYS * 86400 + 1
    assert sp.note(ids[-1], en)                                                   # 30일 지나면 다시
    assert sp.note(ids[-1], Enrichment("업무", "회의록", 0.5, "s", [], model="rule-v1", new_sub="채용")) is None   # 흉내는 제안 안 함
