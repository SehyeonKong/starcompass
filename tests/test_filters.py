"""거르기(FR-S6·S15): 기간·형식·메모 있음 — 단어 검색·거르기만·뜻으로 찾기 모두."""
from fastapi.testclient import TestClient

from starcompass.services import Search, filt_labels, parse_filt
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def test_filters_on_word_search(env):
    st, ing, clock = env["store"], env["ingest"], env["clock"]
    old = ing.add_text("브랜드 캠페인 예전 메모")
    st.backdate(old, clock.now() - 60 * 86400)
    new = ing.add_text("브랜드 캠페인 새 메모")
    pdf = ing.add_file("브랜드 캠페인.pdf", b"%PDF-1.4 broken")
    ing.set_note(new, "중요")
    s = Search(st)
    import time
    clock.t = time.time()                                            # passes는 지금 시각 기준
    st.backdate(old, clock.t - 60 * 86400); st.backdate(new, clock.t - 3600); st.backdate(pdf, clock.t - 3600)
    ids = lambda f: {r["item"]["id"] for r in s.run("브랜드 캠페인", filt=parse_filt(**f))["results"]}  # noqa: E731
    assert ids({}) >= {old, new, pdf}
    assert old not in ids({"since": "30"}) and new in ids({"since": "30"})
    assert ids({"fmt": "pdf"}) == {pdf} and ids({"fmt": "memo"}) == {old, new}
    assert ids({"memo": "1"}) == {new}
    assert filt_labels(parse_filt("7", "hwp", "1")) == ["최근 1주", "한글", "메모 있음"] and parse_filt("99", "zip", "x") == {}


def test_filter_only_browse_and_labels(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        c.post("/api/text", data={"text": "합주 메모"})
        c.post("/api/files", files=[("files", ("셋리스트.pdf", b"%PDF-1.4 x", "application/pdf"))])
        html = c.get("/f/search", params={"fmt": "pdf"}).text
        assert "거른 것 · PDF" in html and "셋리스트" in html and "합주 메모" not in html
        assert 'id="filt-btn"' in c.get("/").text
