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


def test_site_filter(tmp_path):
    """출처 사이트(FR-S6): 링크 많은 사이트가 거르기 창에 뜨고, 고르면 그 사이트(하위 이름 포함) 링크만."""
    from starcompass.services import passes, site_of
    assert site_of("https://www.Brunch.co.kr/@a/1") == "brunch.co.kr" and site_of("https://m.blog.naver.com/x") == "blog.naver.com"
    assert site_of(None) == "" and site_of("메모") == ""
    assert parse_filt(site="naver.com") == {"site": "naver.com"} and parse_filt(site="<script>") == {}
    assert passes({"source_url": "https://blog.naver.com/a", "created_at": 0}, {"site": "naver.com"}, 0)
    assert not passes({"source_url": "https://notnaver.com/a", "created_at": 0}, {"site": "naver.com"}, 0)
    assert not passes({"source_url": None, "created_at": 0}, {"site": "naver.com"}, 0)
    pages = {u: f"<html><head><title>브랜드 사례 {i}</title></head><body><p>브랜드 사례 본문 {i}</p></body></html>"
             for i, u in enumerate(["https://brunch.co.kr/@a/1", "https://brunch.co.kr/@a/2", "https://blog.naver.com/b/3"])}
    app = create_app(str(tmp_path), fetcher=FakeFetcher(pages), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert c.get("/f/sites").text.strip() == ""                                   # 링크 없으면 칸 숨김
        for u in pages:
            c.post("/api/text", data={"text": u})
        c.post("/api/text", data={"text": "브랜드 사례 메모"})
        html = c.get("/f/sites").text
        assert html.index("brunch.co.kr") < html.index("blog.naver.com") and 'data-f="site"' in html
        html = c.get("/f/search", params={"site": "brunch.co.kr"}).text
        assert "거른 것 · brunch.co.kr" in html and html.count("data-item=") == 2
        html = c.get("/f/search", params={"q": "브랜드", "site": "naver.com"}).text
        assert html.count("data-item=") == 1
        assert 'id="filt-sites"' in c.get("/").text
