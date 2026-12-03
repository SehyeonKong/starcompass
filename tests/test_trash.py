"""휴지통(FR-E5)과 정해진 청소(FR-G11)."""
import json

import pytest
from fastapi.testclient import TestClient

from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


@pytest.fixture
def app(tmp_path):
    return create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)


def test_trash_hides_restore_and_undo(app):
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "합주 셋리스트\n리허설 7시"}).json()["id"]
        r = c.post(f"/items/{iid}/delete")
        trig = json.loads(r.headers["HX-Trigger"])
        assert trig["sc-close"] and "휴지통" in trig["sc-toast"]["text"] and trig["sc-toast"]["op"]
        assert st.get(iid) is None and st.counts() == dict(st.counts(), total=0, trash=1)
        assert "합주 셋리스트" not in c.get("/f/search", params={"q": "리허설"}).text           # 검색에서 빠짐
        assert "휴지통" in c.get("/f/search").text and "합주 셋리스트" in c.get("/f/trash").text
        c.post(f"/api/ops/{trig['sc-toast']['op']}/revert")                                    # 알림의 되돌리기
        assert st.get(iid) and "합주 셋리스트" in c.get("/f/search", params={"q": "리허설"}).text
        c.post(f"/items/{iid}/delete")
        c.post(f"/trash/{iid}/restore")
        assert st.get(iid) and st.counts()["trash"] == 0


def test_same_link_after_trash_makes_new(app):
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        a = c.post("/api/text", data={"text": "https://example.com/x"}).json()["id"]
        c.post(f"/items/{a}/delete")
        b = c.post("/api/text", data={"text": "https://example.com/x"}).json()
        assert not b["dup"] and b["id"] != a


def test_cleanup_purges_after_30_days_with_files(app, tmp_path):
    st, clock = app.state.store, app.state.ingest.clock
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/files", files=[("files", ("메모.md", "# 메모\n본문".encode(), "text/markdown"))]).json()["ids"][0]
        path = st.get(iid)["file_path"]
        c.post(f"/items/{iid}/delete")
        assert app.state.ingest.purge_trash() == 0                                          # 아직 30일 안 됨
        clock.t += 31 * 86400
        assert app.state.ingest.purge_trash() == 1
        assert not st.trashed() and not __import__("os").path.exists(path)
        op = st.ops(limit=1)[0]
        assert op["actor"] == "cleanup" and op["kind"] == "trash_purge"
        with pytest.raises(ValueError, match="되돌릴 수 없어요"):
            st.revert(op["id"], clock.t)
        c.post(f"/items/{c.post('/api/text', data={'text': '또 메모'}).json()['id']}/delete")
        html = c.get("/f/trash").text
        tid = st.trashed()[0]["id"]
        c.post(f"/trash/{tid}/purge")
        assert not st.trashed()


def test_trashed_item_is_not_counted_on_check_tab(app):
    """휴지통 자료의 '분류 확인'은 확인 탭 숫자에서 빠짐(목록엔 이미 안 보임). 되살리면 다시 셈. (12/03 목록은 비었는데 숫자 19)"""
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "합주 셋리스트\n리허설 7시"}).json()["id"]
        with st.conn() as db:
            db.execute("INSERT OR REPLACE INTO review_queue(item_id, reason) VALUES(?, '분류가 애매해요')", (iid,))
        before = c.get("/api/counts").json()
        assert before["review"] == 1 and before["check"] >= 1
        c.post(f"/items/{iid}/delete")
        after = c.get("/api/counts").json()
        assert after["review"] == 0 and after["check"] == before["check"] - 1
        assert "합주 셋리스트" not in c.get("/f/review").text
        c.post(f"/trash/{iid}/restore")
        assert c.get("/api/counts").json()["review"] == 1
