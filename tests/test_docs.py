"""새 문서(D36): 직접 쓴 마크다운 — 저장·검색·고치기(이력·되돌리기)·다시 정리, 태그 모음."""
from fastapi.testclient import TestClient

from starcompass.services import Search
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def test_write_edit_revert_doc(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert "새 문서 쓰기" in c.get("/").text and "doc-body" in c.get("/f/newdoc").text
        iid = c.post("/api/docs", data={"title": "합주 회고", "body": "# 좋았던 점\n- 템포 안정\n- 베이스 톤"}).json()["id"]
        it = st.get(iid)
        assert it["kind"] == "doc" and it["title"] == "합주 회고" and "베이스 톤" in it["text"] and it["sub_name"]
        assert any(h["item"]["id"] == iid for h in Search(st).run("베이스 톤")["results"])
        d = c.get(f"/f/item/{iid}").text
        assert "문서 고치기" in d and "data-doc-form" in d
        c.post(f"/items/{iid}/doc", data={"title": "합주 회고 v2", "body": "# 좋았던 점\n- 드럼 필인"})
        it = st.get(iid)
        assert it["title"] == "합주 회고 v2" and "드럼 필인" in it["text"] and "베이스" not in it["text"] and it["ai_state"] == "done"
        assert any(h["item"]["id"] == iid for h in Search(st).run("드럼 필인")["results"])
        op = next(o for o in st.ops(item_id=iid) if o["kind"] == "doc_edit")
        st.revert(op["id"], 2_000_000_000.0)
        assert "베이스 톤" in st.get(iid)["text"] and st.get(iid)["title"] == "합주 회고"
        assert c.post("/api/docs", data={"title": "", "body": "  "}).status_code == 400
        note = c.post("/api/text", data={"text": "그냥 메모"}).json()["id"]
        assert c.post(f"/items/{note}/doc", data={"title": "x", "body": "y"}).status_code == 400   # 메모는 문서 고치기 아님


def test_no_tag_cloud_on_browse(tmp_path):
    """검색 첫 화면의 #태그 모음은 뺌(12/03 사용자 요청), 대신 최근 넣은 것."""
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "합주 메모"}).json()["id"]
        app.state.ingest.set_tags(iid, ["합주", "공연"])
        html = c.get("/f/search").text
        assert "data-tag=" not in html and "#공연" not in html and "최근 넣은 것" in html