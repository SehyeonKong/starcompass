"""지도는 태양계 하나만(12/08 사용자: '별 모양 지도는 그냥 없애버려, 안 쓸 것 같아').
⚙의 '지도 모양' 고르기, 별 배치(A-1), graph_shape 설정을 뺌. 예전에 '별'을 골라 둔 설정이 남아 있어도 태양계로 열림."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher

WEB = Path(__file__).resolve().parents[1] / "starcompass" / "web"
ENGINE = (WEB / "static" / "3d" / "sc-engine.js").read_text(encoding="utf-8")
APP = (WEB / "static" / "app.js").read_text(encoding="utf-8")


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    app.state.store.set_setting("graph_shape", "stars")        # 예전에 '별'을 골라 둔 사람
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        yield c


def test_gear_has_no_shape_choice(client):
    page = client.get("/").text
    assert "data-shape" not in page and "지도 모양" not in page
    prefs = json.loads(re.search(r"data-prefs='([^']*)'", page).group(1))
    assert "shape" not in prefs


def test_shape_setting_is_ignored(client):
    r = client.post("/api/settings/graph", data={"shape": "stars"})   # 예전 화면이 열려 있어도 고장 나지 않음
    assert r.status_code == 200 and "shape" not in r.json()


def test_app_always_mounts_solar():
    assert "view.shape" not in APP and "data-shape" not in APP
    assert "'stars'" not in APP and "starsGlow" not in APP


def test_engine_has_no_star_layout():
    for gone in ("layoutStars", "starsPlace", "buildStarsDecor", "starsGlow", "layout === 'stars'", "layout: 'stars'"):
        assert gone not in ENGINE, gone
    assert "solarGlow:" in ENGINE
