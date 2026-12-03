"""사용자 피드백(12/02): 지난 주간 회고 다시 보기, 묻기 답은 본론만 · 덧붙인 말과 참고 자료는 [+]로."""
import json
from datetime import datetime

from fastapi.testclient import TestClient

from starcompass.services import ASK_SYSTEM, split_more
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def ts(*a):
    return datetime(*a).timestamp()


def test_split_more():
    assert split_more("이번 주 일정 2개\n- 12/3 과제 [E1]\n---\n- 날짜는 LMS에서 확인해요") == \
        ("이번 주 일정 2개\n- 12/3 과제 [E1]", "- 날짜는 LMS에서 확인해요")
    assert split_more("본론만") == ("본론만", "")
    assert split_more("") == ("", "")
    assert "---" in ASK_SYSTEM and "인사" in ASK_SYSTEM            # 덧붙인 말은 구분선 아래로, 군말 없이


def app_at(tmp_path, when):
    clock = FakeClock()
    clock.t = when
    return create_app(str(tmp_path), fetcher=FakeFetcher(), clock=clock, background=False)


def test_answer_folds_extras_and_sources(tmp_path):
    app = app_at(tmp_path, ts(2026, 12, 2, 10))
    ask = app.state.ask
    ask.jobs["j1"] = dict(id="j1", q="이번 주 일정 알려줘", status="done", mode="find", error=None, started=0, todos=[],
                          text="이번 주 일정 1개\n- 12/3(목) 23:59 과제4 [E1]\n---\n- 제출 방법은 LMS 공지를 확인해요",
                          docs=[], evs=[dict(id=7, title="과제4", start_at=ts(2026, 12, 3, 23, 59))])
    with TestClient(app, base_url="http://127.0.0.1") as c:
        html = c.get("/f/answer/j1").text
    main, rest = html.split('class="ans-fold ans-more"', 1)
    assert "과제4" in main and "제출 방법" not in main                      # 본론만 바로 보임
    assert "제출 방법" in rest and "덧붙인 말" in rest
    assert html.count("<details") == 2 and "참고 자료" in html and 'data-event="7"' in html   # 참고 자료도 접힘


def test_past_weekly_reviews(tmp_path):
    app = app_at(tmp_path, ts(2026, 12, 2, 10))                    # 수요일: 이번 주 회고 카드는 안 보이는 때
    st = app.state.store
    for mon, text in (("2026-11-16", "지지난 주 회고"), ("2026-11-23", "지난 주 회고")):
        st.set_setting(f"brief:weekly:{mon}", json.dumps(dict(status="done", text=text, at=0, kind="weekly",
                                                              counts=dict(items=3, done=1, missed=0, next=2, review=0)), ensure_ascii=False))
    st.set_setting("brief:weekly:2026-11-30", json.dumps(dict(status="run", text="", at=0, kind="weekly")))   # 만드는 중은 뺌
    ws = app.state.brief.weeklies()
    assert [w["week"] for w in ws] == ["11.23 – 11.29", "11.16 – 11.22"]
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert "지난 회고" in c.get("/f/brief").text
        h0 = c.get("/f/weekly").text
        assert "지난 주 회고" in h0 and "11.23 – 11.29" in h0
        h1 = c.get("/f/weekly", params={"i": 1}).text
        assert "지지난 주 회고" in h1 and 'aria-label="그 전 주" disabled' in h1
        assert c.get("/f/weekly", params={"i": -1}).text == ""


def test_claude_code_prompt_answer_keeps_code_block_whole():
    """'클로드 코드에 전달해 줄 수 있어?' → 붙여 넣을 프롬프트(``` 블록)로 답하라는 규칙. 블록 안의 ---는 덧붙인 말로 안 자름. 복사 단추."""
    from starcompass.services import ITEM_SYSTEM
    from starcompass.web.mdtext import render_md
    from starcompass.assistant import CHAT_SYSTEM
    for sysp in (ASK_SYSTEM, ITEM_SYSTEM, CHAT_SYSTEM):
        assert "클로드 코드에 붙여 넣을 프롬프트" in sysp and "전달할 수 없다는 설명은 하지 말고" in sysp
    ans = "클로드 코드에 붙여 넣을 프롬프트예요.\n```\nREADME를 읽고 설치해 줘.\n---\n키는 채팅에 쓰지 마.\n```\n---\n- 참고"
    main, more = split_more(ans)
    assert "키는 채팅에 쓰지 마." in main and main.endswith("```") and more == "- 참고"
    h = str(render_md(main))
    assert 'class="code-box prose"' in h and 'data-copy="README를 읽고 설치해 줘.\n---\n키는 채팅에 쓰지 마."' in h
    assert 'class="code-box"' in str(render_md("```\nprint(1)\n```"))        # 진짜 코드는 고정폭 그대로
    h = str(render_md('```\n"따옴표" <b>\n```'))
    assert 'data-copy="&#34;따옴표&#34; &lt;b&gt;"' in h                       # 속성 안전
    assert "code-copy" not in str(render_md("```\n아직 오는 중"))             # 다 오기 전엔 단추 없음
