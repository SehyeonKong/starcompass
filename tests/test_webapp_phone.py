"""폰(홈 화면 웹앱): manifest·아이콘·앱 메타, 맥 밖에서 온 요청은 보기·검색·저장·묻기만."""
from fastapi.testclient import TestClient

from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher

PHONE = "mac.tail1234.ts.net"


def phone_app(tmp_path, monkeypatch):
    monkeypatch.setenv("STARCOMPASS_ALLOWED_HOSTS", PHONE)
    return create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)


def test_manifest_and_meta(tmp_path, monkeypatch):
    app = phone_app(tmp_path, monkeypatch)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        m = c.get("/manifest.webmanifest").json()
        assert m["display"] == "standalone" and m["short_name"] == "스타컴퍼스" and any(i["sizes"] == "512x512" for i in m["icons"])
        html = c.get("/").text
        assert 'apple-mobile-web-app-capable' in html and 'apple-touch-icon' in html and 'viewport-fit=cover' in html
        assert 'class="phone"' not in html                                      # 맥에선 폰 모드 아님
        assert c.get("/static/icons/icon-180.png").status_code == 200


def test_phone_can_do_everything(tmp_path, monkeypatch):
    app = phone_app(tmp_path, monkeypatch)
    st = app.state.store
    with TestClient(app, base_url=f"https://{PHONE}") as c:
        assert 'class="phone"' in c.get("/").text
        iid = c.post("/api/text", data={"text": "폰에서 저장한 메모"}).json()["id"]     # 저장 됨
        assert "폰에서 저장한 메모" in c.get("/f/search", params={"q": "폰에서"}).text
        assert c.post(f"/items/{iid}/note", data={"body": "메모 달기"}).status_code == 200
        pid = st.add_proposal("add_event", dict(title="과제 마감", day="2025-12-01", start="", kind="deadline"), 1.0)
        assert c.post(f"/proposals/{pid}/ok").status_code == 200                       # 승인도 폰에서(사용자 결정 12/02)
        assert st.get_proposal(pid)["status"] != "pending"
        assert c.post(f"/items/{iid}/delete").status_code != 403                       # 지우기도(휴지통)
        assert c.post("/api/settings/text", data={"size": "xl"}).status_code == 200
        html = c.get("/f/review").text
        assert "mac-only" not in html


def test_phone_hides_map_tab(tmp_path, monkeypatch):
    app = phone_app(tmp_path, monkeypatch)
    with TestClient(app, base_url=f"https://{PHONE}") as c:
        html = c.get("/").text
        assert 'class="phone"' in html and 'id="t-map" class="no-phone"' in html
    css = open("starcompass/web/static/app.css", encoding="utf-8").read()
    assert "body.phone .no-phone" in css and "repeat(4, 1fr)" in css


def test_phone_calendar_starts_below_notch():
    css = open("starcompass/web/static/app.css", encoding="utf-8").read()
    phone = css[css.index("@media (max-width: 560px)"):]
    assert "#p-cal { top: calc(112px + env(safe-area-inset-top))" in phone.replace("#p-find, #p-check, ", "")   # #p-cal top:112px 고정이 폰 규칙을 이기던 문제
    assert ".ev-add input { flex: 1; min-width: 0;" in css                                                # 입력칸이 + 버튼을 밀어내지 않게
