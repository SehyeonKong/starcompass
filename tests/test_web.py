import pytest
from fastapi.testclient import TestClient

from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def test_home_empty_shows_seed_button(client):
    r = client.get("/")
    assert r.status_code == 200 and "예시 자료" in r.text and "무엇이든 붙여넣거나" in r.text


def test_save_note_then_list_search_detail(client):
    r = client.post("/api/text", data={"text": "합주 셋리스트\n리허설 7시", "as_note": 1})
    iid = r.json()["id"]
    assert "합주 셋리스트" in client.get("/f/list").text
    s = client.get("/f/search", params={"q": "리허설"}).text
    assert "<mark>리허설</mark>" in s and "이 글 메모로 저장" in s
    d = client.get(f"/items/{iid}").text
    assert "음악" in d and "합주·공연" in d


def test_html_is_escaped(client):
    iid = client.post("/api/text", data={"text": "<script>alert(1)</script> 메모", "as_note": 1}).json()["id"]
    assert "<script>alert(1)</script>" not in client.get(f"/items/{iid}").text


def test_upload_and_original(client):
    r = client.post("/api/files", files=[("files", ("믹싱.md", "# 믹싱 메모\n컴프레서".encode(), "text/markdown"))])
    iid = r.json()["ids"][0]
    o = client.get(f"/items/{iid}/original")
    assert o.status_code == 200 and "컴프레서" in o.text


def test_move_note_title_delete(client):
    iid = client.post("/api/text", data={"text": "고양이 사료 고르는 법", "as_note": 1}).json()["id"]
    sub = client.app.state.store.sub_id("생활", "요리·장보기")
    client.post(f"/items/{iid}/move", data={"sub_id": sub})
    client.post(f"/items/{iid}/note", data={"body": "다음 달에 다시"})
    client.post(f"/items/{iid}/title", data={"title": "사료 메모"})
    it = client.app.state.store.get(iid)
    assert it["sub_name"] == "요리·장보기" and it["note"] == "다음 달에 다시" and it["title"] == "사료 메모"
    client.post(f"/items/{iid}/delete")
    assert client.app.state.store.get(iid) is None


def test_cross_site_post_blocked(client):
    r = client.post("/api/text", data={"text": "x", "as_note": 1}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_seed_and_graph(client):
    n = client.post("/api/seed").json()["added"]
    assert n == 73
    g = client.get("/api/graph").json()
    total = sum(len(s["items"]) for c in g["categories"] for s in c["subs"])
    assert total == 73 and g["live"]
    assert client.post("/api/seed").status_code == 400
    assert "3D 구조" in client.get("/graph").text


def test_graph_settings_validated(client):
    assert client.post("/api/settings/graph", data={"shape": "stars"}).json()["shape"] == "stars"
    assert client.post("/api/settings/graph", data={"shape": "cube"}).status_code == 400
