"""자동 허용(FR-G7~9): [앞으로 자동] → 같은 출처·같은 일은 바로, 위험한 일 거절, 1시간 20건 넘으면 멈춤."""
import pytest
from fastapi.testclient import TestClient

from starcompass.autoallow import HOURLY_MAX
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


class Note:
    def __init__(self):
        self.sent = []

    def notify(self, t, b, s=""):
        self.sent.append(t)


@pytest.fixture
def app(tmp_path):
    return create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False, notifier=Note())


def prop(st, n, src="자료 속 기한"):
    return st.add_proposal("add_event", dict(title=f"과제 {n} 마감", day="2025-12-01", start="", kind="deadline"), 1_764_000_000.0,
                           dedupe_key=f"k{n}", source=src)


def test_remember_then_auto(app):
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        p1 = prop(st, 1)
        assert st.get_proposal(p1)["status"] == "pending"
        c.post(f"/proposals/{p1}/ok", data={"remember": 1})
        assert st.get_proposal(p1)["status"] == "approved" and st.auto_rules()[0]["source"] == "자료 속 기한"
        p2 = prop(st, 2)                                                          # 같은 출처·같은 일 → 바로
        assert st.get_proposal(p2)["status"] == "approved"
        op = next(o for o in st.ops(limit=10) if o["proposal_id"] == p2)
        assert op["actor"] == "automation" and op["auto_rule_id"] == st.auto_rules()[0]["id"]
        p3 = prop(st, 3, src="마감 준비 계획")                                    # 다른 출처 → 기다림
        assert st.get_proposal(p3)["status"] == "pending"
        assert st.auto_rules()[0]["use_count"] == 1
        html = c.get("/f/autoallow").text
        assert "자료 속 기한 → 달력에 넣기" in html and "1번" in html
        c.post(f"/api/auto-allow/{st.auto_rules()[0]['id']}", data={"on": 0})      # 끄기
        assert st.get_proposal(prop(st, 4))["status"] == "pending"
        st.revert(op["id"], 1_764_000_100.0)                                        # 자동 처리도 되돌림
        assert st.get_proposal(p2)["status"] == "pending"


def test_dangerous_refused(app):
    st = app.state.store
    pid = st.add_proposal("purge", dict(ids=[1]), 1.0, source="정해진 청소")
    with pytest.raises(ValueError, match="위험"):
        app.state.autoallow.remember(pid)


def test_pause_after_20_per_hour(app):
    st, nf = app.state.store, app.state.autoallow.notifier
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        c.post(f"/proposals/{prop(st, 0)}/ok", data={"remember": 1})
        for n in range(1, HOURLY_MAX + 1):
            prop(st, n)
        last = prop(st, 99)
        assert st.get_proposal(last)["status"] == "pending" and app.state.autoallow.paused()   # 멈추고 기다림
        assert any("멈춤" in t for t in nf.sent)
        assert "자동 처리를 잠깐 멈췄어요" in c.get("/f/autoallow").text
