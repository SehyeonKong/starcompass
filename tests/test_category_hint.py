"""분류 설명(12/03 사용자: 개발은 프로젝트 이름별로): 소분류 '무엇이 들어가나'·대분류 '나누는 기준'을 Claude 정리가 같이 봄."""
import pytest
from fastapi.testclient import TestClient

from starcompass.adapters.claude_enricher import ClaudeEnricher
from starcompass.enrich_spec import Spec, prompt, validate
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher
from tests.test_enrich import GOLDEN
from tests.test_review_subs import CycleRunner


def test_hint_store_tree_and_revert(env):
    st = env["store"]
    top = next(c["id"] for c in st.tree() if c["name"] == "개발")
    sub = st.add_category("CareLink", top, 1.0)["sub_id"]
    r = st.set_category_hint(sub, "  치매 어르신 돌봄 앱  ·도어락 ", 2.0)
    st.set_category_hint(top, "소분류 = 프로젝트 이름", 3.0)
    assert r["hint"] == "치매 어르신 돌봄 앱 ·도어락"
    dev = next(c for c in st.tree() if c["name"] == "개발")
    assert dev["hint"] == "소분류 = 프로젝트 이름" and next(s for s in dev["subs"] if s["id"] == sub)["hint"].startswith("치매")
    assert st.hints() == {("개발", ""): "소분류 = 프로젝트 이름", ("개발", "CareLink"): "치매 어르신 돌봄 앱 ·도어락"}
    with pytest.raises(ValueError, match="80자"):
        st.set_category_hint(sub, "가" * 81, 4.0)
    st.revert(r["op_id"], 5.0)                                     # 되돌리면 설명 없음
    assert ("개발", "CareLink") not in st.hints()
    st.set_category_hint(top, "", 6.0)                             # 빈 글 = 지움
    assert st.hints() == {}


def test_prompt_shows_hints_and_rule():
    spec = Spec([("개발", "CareLink"), ("개발", "간판"), ("기타", "모음")], [],
                {("개발", "CareLink"): "치매 돌봄 앱·도어락", ("개발", ""): "소분류 = 프로젝트 이름"})
    p, _ = prompt(spec, "제목", "본문")
    assert "- 개발 > CareLink — 치매 돌봄 앱·도어락" in p and "- 개발 > 간판\n" in p
    assert "<분류 기준>\n- 개발: 소분류 = 프로젝트 이름\n</분류 기준>" in p
    assert "<분류 기준>" not in prompt(Spec([("기타", "모음")], []), "t", "b")[0]   # 설명이 없으면 칸도 없음


def test_project_name_new_sub_kept_whole():
    spec = Spec([("개발", "CareLink"), ("기타", "모음")], [])
    out = validate(dict(GOLDEN, category={"path": "개발 > CareLink", "confidence": 0.5, "alternatives": []},
                        new_sub="Band Grant Hub"), spec, ("기타", "모음"))
    assert out["new_sub"] == "Band Grant Hub"                     # 예전엔 12자에서 잘렸음


def test_hint_api_catlist_and_enricher_sees_it(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    seen = []

    class Spy(CycleRunner):
        def run_json(self, system, p, *a):
            seen.append(p)
            return super().run_json(system, p, *a)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        top = next(x["id"] for x in st.tree() if x["name"] == "개발")
        sub = c.post("/api/categories", data={"name": "전세프로텍터", "parent_id": str(top)}).json()["sub_id"]
        assert c.post(f"/api/categories/{sub}/hint", data={"hint": "등기부 PDF 위험 키워드 분석"}).json()["op_id"]
        assert c.post(f"/api/categories/{sub}/hint", data={"hint": "가" * 81}).status_code == 400
        html = c.get("/f/catlist").text
        assert 'value="등기부 PDF 위험 키워드 분석"' in html and 'data-act="hint"' in html and "나누는 기준" in html
        app.state.ingest.enricher = ClaudeEnricher(Spy(GOLDEN), lambda: Spec(st.pairs(), st.top_tags(), st.hints()))
        c.post("/api/text", data={"text": "전세 계약 전에 등기부 확인"})
    assert any("전세프로텍터 — 등기부 PDF 위험 키워드 분석" in p for p in seen)
