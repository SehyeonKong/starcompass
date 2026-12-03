"""소개 카드(12/03 사용자): 개발 프로젝트를 열면 무엇인지·진행 단계·다음 할 일·'개발은 Claude Code로' 명령이 맨 위에."""
import pytest
from fastapi.testclient import TestClient

from starcompass.about import CC_PROMPT, about_card, clean_about
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher

TEXT = """간판으로 배우는 한국어 Android 앱.
방한 외국인용, Flutter + ML Kit.

단계: v1.0.2 완성 · 출시 보류
다음: 청취·중국어 검수
- 개인정보처리방침 URL
폴더: ~/dev/ganpan/korean_signboard
기준: 12/03"""


def test_card_parses_lines():
    c = about_card(TEXT)
    assert c["intro"] == ["간판으로 배우는 한국어 Android 앱. 방한 외국인용, Flutter + ML Kit."]
    assert c["stage"] == "v1.0.2 완성 · 출시 보류"
    assert c["next"] == ["청취·중국어 검수", "개인정보처리방침 URL"]
    assert c["folder"] == "~/dev/ganpan/korean_signboard" and c["asof"] == "12/03"
    assert c["cc"] == f'cd ~/dev/ganpan/korean_signboard && claude "{CC_PROMPT}"'      # ~는 셸이 풀게 따옴표 밖
    assert about_card("  ") is None and about_card("소개만")["cc"] == ""
    assert about_card("폴더: ~/dev/a b")["cc"].startswith("cd '~/dev/a b'")             # 띄어쓰기 있으면 감쌈
    with pytest.raises(ValueError):
        clean_about("가" * 1501)


def test_about_api_sub_drawer_catlist_and_revert(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        sub = st.sub_id("개발", "Flutter")
        assert 'class="proj"' not in c.get(f"/f/sub/{sub}").text                       # 소개가 없으면 카드 없음
        r = c.post(f"/api/categories/{sub}/about", data={"about": TEXT}).json()
        html = c.get(f"/f/sub/{sub}").text
        assert 'class="proj"' in html and "v1.0.2 완성 · 출시 보류" in html and "개인정보처리방침 URL" in html
        assert "개발은 Claude Code로 해 줘요" in html and 'data-copy="cd ~/dev/ganpan/korean_signboard &amp;&amp; claude' in html
        assert "12/03 기준" in html
        cl = c.get("/f/catlist").text
        assert 'name="about"' in cl and 'data-act="about"' in cl and "v1.0.2 완성" in cl         # 고치기에서 직접 고침
        assert c.post(f"/api/categories/{sub}/about", data={"about": "가" * 1501}).status_code == 400
        c.post(f"/api/ops/{r['op_id']}/revert")
        assert 'class="proj"' not in c.get(f"/f/sub/{sub}").text and st.category_about(sub) == ""
