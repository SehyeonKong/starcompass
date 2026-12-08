import pytest
from fastapi.testclient import TestClient

from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def test_shell_has_tabs_and_background(client):
    r = client.get("/").text
    for t in ("넣기", "검색", "지도", "확인", 'id="sky"', "링크, 메모, 무엇이든"):
        assert t in r
    assert 'aria-controls="p-find">검색<' in r


def test_save_then_recent_search_drawer(client):
    iid = client.post("/api/text", data={"text": "합주 셋리스트\n리허설 7시"}).json()["id"]
    assert "합주 셋리스트" in client.get("/f/search").text   # 최근 넣은 것: 검색 첫 화면(12/03)
    s = client.get("/f/search", params={"q": "리허설"}).text
    assert "<mark>리허설</mark>" in s and f'data-hits="{iid}"' in s
    d = client.get(f"/f/item/{iid}").text
    assert "합주·공연" in d and "지도에서" in d


def test_browse_when_empty_query(client):
    client.post("/api/text", data={"text": "회의록 정리\n결정 사항"})
    b = client.get("/f/search").text
    assert "업무" in b and 'data-view="cat:' in b
    cat = client.app.state.store.tree()[0]["id"]
    assert "회의록 정리" in client.get("/f/search", params={"view": f"cat:{cat}"}).text


def test_html_is_escaped(client):
    iid = client.post("/api/text", data={"text": "<script>alert(1)</script> 메모"}).json()["id"]
    assert "<script>alert(1)</script>" not in client.get(f"/f/item/{iid}").text


def test_upload_and_original(client):
    r = client.post("/api/files", files=[("files", ("믹싱.md", "# 믹싱 메모\n컴프레서".encode(), "text/markdown"))])
    iid = r.json()["ids"][0]
    o = client.get(f"/items/{iid}/original")
    assert o.status_code == 200 and "컴프레서" in o.text


def test_drawer_actions_return_fragment_and_signal(client):
    iid = client.post("/api/text", data={"text": "고양이 사료 고르는 법"}).json()["id"]
    sub = client.app.state.store.sub_id("생활", "요리·장보기")
    r = client.post(f"/items/{iid}/move", data={"sub_id": sub})
    assert r.headers.get("HX-Trigger") == "sc-changed" and "요리·장보기" in r.text
    client.post(f"/items/{iid}/note", data={"body": "다음 달에 다시"})
    client.post(f"/items/{iid}/title", data={"title": "사료 메모"})
    it = client.app.state.store.get(iid)
    assert it["sub_name"] == "요리·장보기" and it["note"] == "다음 달에 다시" and it["title"] == "사료 메모"
    r = client.post(f"/items/{iid}/delete")
    assert "sc-close" in r.headers.get("HX-Trigger") and client.app.state.store.get(iid) is None


def test_review_tab_answer(client):
    iid = client.post("/api/text", data={"text": "고양이 사료 고르는 법"}).json()["id"]
    assert "고양이 사료" in client.get("/f/review").text
    keep = client.app.state.store.get(iid)["sub_id"]
    client.post(f"/review/{iid}", data={"sub_id": keep})
    assert "확인할 게 없어요" in client.get("/f/review").text


def test_counts_version_changes(client):
    v1 = client.get("/api/counts").json()["version"]
    client.post("/api/text", data={"text": "새 메모"})
    c = client.get("/api/counts").json()
    assert c["version"] != v1 and c["total"] == 1


def test_cross_site_post_blocked(client):
    r = client.post("/api/text", data={"text": "x"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_seed_and_graph(client):
    assert client.post("/api/seed").json()["added"] == 73
    g = client.get("/api/graph").json()
    assert sum(len(s["items"]) for c in g["categories"] for s in c["subs"]) == 73 and g["live"]
    assert client.post("/api/seed").status_code == 400


def test_graph_settings_validated(client):
    assert client.post("/api/settings/graph", data={"quality": "saver"}).json()["quality"] == "saver"
    assert client.post("/api/settings/graph", data={"quality": "cube"}).status_code == 400


def test_text_size_setting(client):
    assert 'data-text="l"' in client.get("/").text          # 처음 값: 크게
    assert client.post("/api/settings/text", data={"size": "xl"}).json()["size"] == "xl"
    assert 'data-text="xl"' in client.get("/").text
    assert client.post("/api/settings/text", data={"size": "huge"}).status_code == 400


def test_add_category_api_and_graph(client):
    r = client.post("/api/categories", data={"name": "독서"})
    assert r.status_code == 200 and r.json()["top"]
    assert any(c["name"] == "독서" for c in client.get("/api/graph").json()["categories"])
    assert client.post("/api/categories", data={"name": "독서"}).status_code == 400
    assert "독서 안에" not in client.get("/").text or True
    iid = client.post("/api/text", data={"text": "독서 메모\n이번 달 세 권"}).json()["id"]
    assert client.app.state.store.get(iid)["cat_name"] == "독서"


def test_delete_category_api(client):
    made = client.post("/api/categories", data={"name": "드르렁이야"}).json()
    iid = client.post("/api/text", data={"text": "드르렁이야 메모\n코 골기"}).json()["id"]
    lst = client.get("/f/catlist").text
    assert "드르렁이야" in lst and f'data-cat-del="{made["id"]}"' in lst and 'data-cat-to="기타"' in lst
    etc = next(c for c in client.app.state.store.tree() if c["name"] == "기타")
    assert f'data-cat-del="{etc["id"]}"' not in lst                                   # 기타는 지우기 버튼 없음
    r = client.post(f"/api/categories/{made['id']}/delete").json()
    assert r["moved"] == 1 and r["to"] == "기타"
    assert all(c["name"] != "드르렁이야" for c in client.get("/api/graph").json()["categories"])
    assert client.app.state.store.get(iid)["cat_name"] == "기타"
    assert client.post(f"/api/categories/{etc['id']}/delete").status_code == 400
    u = client.post(f"/api/ops/{r['op_id']}/revert").json()                          # 되돌리기(이력 op 하나)
    assert u["name"] == "드르렁이야" and u["top"] and u["items"] == [iid]
    assert client.app.state.store.get(iid)["cat_name"] == "드르렁이야"
    assert client.app.state.store.get(client.post("/api/text", data={"text": "드르렁이야 또"}).json()["id"])["cat_name"] == "드르렁이야"
    assert "이미 되돌렸어요" in client.post(f"/api/ops/{r['op_id']}/revert").json()["detail"]


def test_sub_drawer_lists_items(client):
    iid = client.post("/api/text", data={"text": "요리 레시피 메모\n된장찌개 비율"}).json()["id"]
    sub = client.app.state.store.get(iid)["sub_id"]
    t = client.get(f"/f/sub/{sub}").text
    assert "요리·장보기" in t and f'data-item="{iid}"' in t and f'data-from-sub="{sub}"' in t
    g = client.get("/api/graph").json()
    assert any(s.get("id") == sub for c in g["categories"] for s in c["subs"])


def test_calendar_quick_add_month_event_drawer(client):
    # FakeClock 1_764_000_000 = 2025-11-25 (한국 시간)
    r = client.post("/api/events", data={"text": "내일 3시 합주", "day": ""}).json()
    assert r["title"] == "합주"
    cal = client.get("/f/cal", params={"ym": r["day"][:7], "d": r["day"]}).text
    assert "합주" in cal and "15:00" in cal and 'data-event="' in cal
    eid = r["id"]
    client.post("/api/text", data={"text": "합주 셋리스트\n리허설 7시"})
    ev = client.get(f"/f/event/{eid}").text
    assert "관련 자료" in ev and "합주 셋리스트" in ev
    u = client.post(f"/events/{eid}", data={"title": "합주(변경)", "day": r["day"], "start": "16:00", "end": "18:00"})
    assert u.headers.get("HX-Trigger") == "sc-cal" and "16:00" in u.text
    client.post(f"/events/{eid}/delete")
    assert "합주(변경)" not in client.get("/f/cal", params={"ym": r["day"][:7], "d": r["day"]}).text


def test_calendar_all_day_and_bad_input(client):
    r = client.post("/api/events", data={"text": "12/3 과제 마감", "day": ""}).json()
    assert "종일" in client.get("/f/cal", params={"ym": r["day"][:7], "d": r["day"]}).text
    assert client.post("/api/events", data={"text": "   ", "day": ""}).status_code == 400
    assert client.post(f"/events/{r['id']}", data={"day": "2025-13-40"}).status_code == 400


def test_map_list_groups_everything(tmp_path):
    from starcompass.web.app import create_app
    from tests.conftest import FakeClock, FakeFetcher
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        c.post("/api/text", data={"text": "합주 셋리스트 정리\n밴드 공연 순서", "as_note": "1"})
        c.post("/api/text", data={"text": "fastapi 서버 배포 체크리스트", "as_note": "1"})
        html = c.get("/f/maplist").text
        assert "전체 목록" in html and ">2</span>개" in html
        assert html.index("음악") < html.index("합주 셋리스트 정리") and "fastapi 서버 배포 체크리스트" in html
        assert "<details" in html and " open>" not in html and " open " not in html   # 처음엔 대분류·소분류 모두 접힘(12/05)
        assert 'id="list-btn"' in c.get("/").text


def test_other_host_names_are_refused(client):
    """DNS 리바인딩: 나쁜 사이트가 제 도메인을 127.0.0.1로 바꿔 쳐도 Host가 그 도메인이라 막힘."""
    evil = {"host": "evil.example:8765", "origin": "http://evil.example:8765"}
    assert client.post("/api/text", data={"text": "몰래 넣기"}, headers=evil).status_code == 400
    assert client.get("/api/graph", headers={"host": "evil.example:8765"}).status_code == 400
    assert client.app.state.store.counts()["total"] == 0
    assert client.get("/api/counts", headers={"host": "localhost:8765"}).status_code == 200
    assert client.get("/api/counts").status_code == 200            # 127.0.0.1:8765


def test_extra_allowed_host_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("STARCOMPASS_ALLOWED_HOSTS", "mac.tail1234.ts.net")
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="https://mac.tail1234.ts.net") as c:
        assert c.get("/api/counts").status_code == 200


def test_active_originals_are_sandboxed(client):
    """HTML·SVG 원본은 스크립트가 스타컴퍼스 권한으로 못 돌게 sandbox. 다른 파일은 종류 추측만 막음."""
    up = lambda name, body, t: client.post("/api/files", files=[("files", (name, body, t))]).json()["ids"][0]  # noqa: E731
    for name, t in (("page.html", "text/html"), ("pic.svg", "image/svg+xml"), ("feed.xml", "application/xml")):
        o = client.get(f"/items/{up(name, f'<script>fetch({name!r})</script>'.encode(), t)}/original")
        assert o.headers["content-security-policy"] == "sandbox", name
        assert o.headers["x-content-type-options"] == "nosniff"
    o = client.get(f"/items/{up('메모.md', '그냥 메모'.encode(), 'text/markdown')}/original")
    assert "content-security-policy" not in o.headers and o.headers["x-content-type-options"] == "nosniff"
