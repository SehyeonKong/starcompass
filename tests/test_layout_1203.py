"""12/03 화면 배치: 검색 탭이 맨 왼쪽, 넣기는 입력칸만(가운데), 브리핑은 일정 탭, 목록 거르기 칸 없음."""
from fastapi.testclient import TestClient

from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def test_layout_after_1203(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        page = c.get("/").text
        assert page.index('id="t-find"') < page.index('id="t-add"') < page.index('id="t-map"')
        # 첫 화면: 맥 = 지도(12/04 사용자, 그 전엔 검색)
        assert '<body data-tab="map" ' in page and 'id="t-map" class="no-phone" data-tab="map" aria-selected="true"' in page
        assert 'aria-labelledby="t-map">' in page and 'aria-labelledby="t-find" hidden>' in page and 'aria-labelledby="t-add" hidden>' in page
        add = page[page.index('id="p-add"'):page.index('id="p-find"')]
        assert 'id="brief"' not in add and "recent" not in add
        due = page[page.index('id="p-due"'):page.index('id="p-check"')]
        assert 'id="brief"' in due and 'id="due"' in due
        c.post("/api/text", data={"text": "합주 메모"})
        assert "list-filter" not in c.get("/f/maplist").text
