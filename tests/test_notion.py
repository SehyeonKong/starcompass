"""노션 공개 페이지 본문 읽기(가짜 노션 응답으로) + 링크 본문 다시 받기."""
import pytest
from fastapi.testclient import TestClient

from starcompass.adapters.notion import NotionReader, api_base, is_notion, page_id, rich
from starcompass.ports import FetchError
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher

PID = "421cf5e4-0014-8186-8726-c2d0d98bee2b"
URL = "https://magenta-poultry-d6e.notion.site/ZIP-421cf5e4001481868726c2d0d98bee2b?pvs=149"


def blk(bid, type_, title=None, content=None, **props):
    p = dict(props)
    if title is not None:
        p["title"] = [[title]]
    v = {"id": bid, "type": type_, "properties": p, "content": content or [], "alive": True}
    return {bid: {"spaceId": "s", "value": {"value": v, "role": "reader"}}}


class FakeNotion:
    """loadPageChunk 흉내: 첫 페이지는 두 번에 나눠 주고, 토글 안(t1-a)은 토글을 따로 받아야 옴."""
    def __init__(self):
        self.calls = []
        root = blk(PID, "page", "해커톤 세팅 복붙 자료", ["h", "b", "t1", "tb", "c", "sub", "img"])
        self.first = {**root, **blk("h", "sub_header", "1️⃣ 설치하기"), **blk("b", "bulleted_list", "공식 저장소에서만", ["b1"]),
                      **blk("b1", "text", "다른 곳은 악성코드 위험"), **blk("t1", "toggle", "자주 막히는 부분", ["t1-a"])}
        self.second = {**blk("tb", "table", None, ["r1", "r2"]), **blk("r1", "table_row", None, x=[["칸"]], y=[["내용"]]),
                       **blk("r2", "table_row", None, x=[["설치"]], y=[["두 줄"]]),
                       **blk("c", "code", "/plugin install ecc@ecc", language=[["Plain Text"]]),
                       **blk("sub", "page", "하위 페이지", ["secret"]), **blk("secret", "text", "하위 페이지 속 글"),
                       **blk("img", "image", None, caption=[["저장소 화면"]])}
        self.second["tb"]["value"]["value"]["format"] = {"table_block_column_order": ["x", "y"]}
        self.toggle = blk("t1-a", "text", "설치가 안 되면 버전 확인")

    def __call__(self, url, payload):
        self.calls.append((url, payload["pageId"], payload["chunkNumber"]))
        if payload["pageId"] == PID:
            if payload["chunkNumber"] == 0:
                return {"cursor": {"stack": [[{"id": PID, "index": 4}]]}, "recordMap": {"block": self.first}}
            return {"cursor": {"stack": []}, "recordMap": {"block": self.second}}
        if payload["pageId"] == "t1":
            return {"cursor": {"stack": []}, "recordMap": {"block": self.toggle}}
        raise FetchError("없음")


def test_page_id_and_hosts():
    assert page_id(URL) == PID
    assert page_id(f"https://www.notion.so/{PID}") == PID
    assert page_id("https://www.notion.so/ws/DB-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa?p=421cf5e4001481868726c2d0d98bee2b") == PID
    assert page_id("https://x.notion.site/no-id-here") is None
    assert is_notion(URL) and is_notion("https://www.notion.so/x") and not is_notion("https://notion.site.evil.com/x")
    assert api_base(URL) == "https://magenta-poultry-d6e.notion.site/api/v3"
    assert api_base(f"https://www.notion.so/{PID}") == "https://www.notion.so/api/v3"


def test_rich_text_links_and_dates():
    assert rich([["출처: "], ["github.com/a/b", [["a", "http://github.com/a/b"]]]]) == "출처: github.com/a/b"
    assert rich([["여기", [["a", "https://x.com/p"]]]]) == "여기(https://x.com/p)"
    assert rich([["‣", [["d", {"start_date": "2026-12-02"}]]]]) == "2026-12-02"


def test_reader_walks_chunks_toggles_tables_and_skips_subpages():
    fake = FakeNotion()
    title, text = NotionReader(fake).read(URL)
    assert title == "해커톤 세팅 복붙 자료"
    assert [c[1:] for c in fake.calls] == [(PID, 0), (PID, 1), ("t1", 0)]   # 이어 받기 + 토글 채우기
    assert all(c[0].endswith("/api/v3/loadPageChunk") for c in fake.calls)
    assert "## 1️⃣ 설치하기" in text and "- 공식 저장소에서만" in text and "  다른 곳은 악성코드 위험" in text
    assert "▸ 자주 막히는 부분" in text and "  설치가 안 되면 버전 확인" in text
    assert "칸 | 내용" in text and "설치 | 두 줄" in text
    assert "```\n/plugin install ecc@ecc\n```" in text
    assert "📄 하위 페이지" in text and "하위 페이지 속 글" not in text
    assert "[사진] 저장소 화면" in text


def test_reader_limits_calls_and_fails_on_private():
    fake = FakeNotion()
    NotionReader(fake, max_calls=1).read(URL)
    assert len(fake.calls) == 1
    with pytest.raises(FetchError):
        NotionReader(lambda u, p: {"cursor": {"stack": []}, "recordMap": {"block": {}}}).read(URL)


def test_ingest_uses_notion_then_falls_back(env):
    env["ingest"].notion = NotionReader(FakeNotion())
    iid = env["ingest"].add_text(URL)
    it = env["store"].get(iid)
    assert it["title"] == "해커톤 세팅 복붙 자료" and "설치가 안 되면" in it["text"] and it["extract_method"] == "notion"

    def broken(u, p):
        raise FetchError("노션이 바꿈")
    other = "https://other.notion.site/Page-0123456789abcdef0123456789abcdef"
    env["fetcher"].pages[other] = "<html><head><title>Notion 소개</title></head><body><p>한 줄</p></body></html>"
    env["ingest"].notion = NotionReader(broken)
    it2 = env["store"].get(env["ingest"].add_text(other))
    assert it2["extract_method"] != "notion" and it2["extract_state"] == "done"


def test_refetch_link_reads_again(env, tmp_path):
    url = "https://example.com/a"
    env["fetcher"].pages[url] = "<html><head><title>처음</title></head><body><p>옛 본문</p></body></html>"
    iid = env["ingest"].add_text(url)
    env["fetcher"].pages[url] = "<html><head><title>바뀜</title></head><body><p>새 본문 내용</p></body></html>"
    env["ingest"].refetch(iid)
    it = env["store"].get(iid)
    assert "새 본문" in it["text"] and it["ai_state"] == "done" and it["index_state"] == "done"
    note = env["ingest"].add_text("그냥 메모", as_note=True)
    with pytest.raises(ValueError):
        env["ingest"].refetch(note)


def test_refetch_endpoint_and_button(tmp_path):
    fetcher = FakeFetcher({"https://example.com/b": "<html><head><title>B</title></head><body><p>본문</p></body></html>"})
    app = create_app(str(tmp_path / "d"), fetcher=fetcher, clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "https://example.com/b"}).json()["id"]
        assert "본문 다시 받기" in c.get(f"/f/item/{iid}").text
        r = c.post(f"/items/{iid}/refetch")
        assert r.status_code == 200 and r.headers.get("HX-Trigger") == "sc-changed"


def test_item_drawer_order_memo_and_ask_before_body(tmp_path):
    """자료 창: 요약 → 내 메모 → 묻기(요약·쉽게 설명·할 일) → 본문 순(긴 본문 밑으로 묻기 답이 밀리지 않게)."""
    url = "https://example.com/long"
    body = "".join(f"<p>본문 {i}번째 문단</p>" for i in range(30))
    app = create_app(str(tmp_path / "d"), fetcher=FakeFetcher({url: f"<html><head><title>긴 글</title></head><body>{body}</body></html>"}),
                     clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": url}).json()["id"]
        c.post(f"/items/{iid}/note", data={"body": "내 메모 한 줄"})
        h = c.get(f"/f/item/{iid}").text
        css = c.get("/static/app.css").text
    assert h.index('class="memo-view"') < h.index('class="ask-box"') < h.index('id="item-ask"') < h.index('class="read"')
    assert "white-space: nowrap" in css.split(".btn-main, .btn-sub {", 1)[1].split("}", 1)[0]   # '아직 유효'가 세로로 깨지지 않게
