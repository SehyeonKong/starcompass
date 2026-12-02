"""같은 링크·같은 파일은 새로 만들지 않고 '이미 있음' + 저장 기록만(FR-C5, PRD §6.1)."""
from fastapi.testclient import TestClient

from starcompass.store import canonical_url
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def test_canonical_url():
    a = canonical_url("https://www.Example.com/post/1/?utm_source=x&b=2&a=1#top")
    assert a == canonical_url("http://example.com/post/1?a=1&b=2&fbclid=zz") == "https://example.com/post/1?a=1&b=2"
    assert canonical_url("https://m.youtube.com/watch?v=abc&si=xyz") == "https://youtube.com/watch?v=abc"
    assert canonical_url("https://example.com/a") != canonical_url("https://example.com/b")


def test_same_link_and_same_file(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        a = c.post("/api/text", data={"text": "https://www.instagram.com/p/ABC/?igsh=1"}).json()
        b = c.post("/api/text", data={"text": "https://instagram.com/p/ABC"}).json()
        assert not a["dup"] and b["dup"] and b["id"] == a["id"] and st.counts()["total"] == 1
        note = c.post("/api/text", data={"text": "https://instagram.com/p/ABC", "as_note": 1}).json()
        assert not note["dup"]                                                   # 메모로 저장하면 따로
        f1 = c.post("/api/files", files=[("files", ("a.md", b"# same\nbody", "text/markdown"))]).json()
        f2 = c.post("/api/files", files=[("files", ("다른 이름.md", b"# same\nbody", "text/markdown")),
                                         ("files", ("새것.md", b"# new", "text/markdown"))]).json()
        assert f2["dups"] == f1["ids"] and len(f2["ids"]) == 1 and st.counts()["total"] == 4
        with st.conn() as db:
            assert db.execute("SELECT COUNT(*) FROM captures WHERE item_id = ?", (a["id"],)).fetchone()[0] == 2
        files = list((tmp_path / "files").rglob("*.md"))
        assert len(files) == 2                                                   # 중복 파일은 디스크에도 안 남김


def test_old_items_get_canonical_on_open(tmp_path):
    from starcompass.store import Store
    st = Store(str(tmp_path / "s.db"))
    iid = st.create_item("link", 1.0, "input", source_url="https://www.a.com/x/")
    with st.conn() as db:
        db.execute("UPDATE items SET canonical_url = NULL")
    assert st.find_same(url="https://a.com/x") is None
