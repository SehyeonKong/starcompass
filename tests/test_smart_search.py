"""뜻으로 찾기(SRS §6.5): 검색어 풀기 → 후보 → 고르기, 실패·한도·캐시·앞 검색 버리기, 비공개 빼기."""
import json

import pytest
from fastapi.testclient import TestClient

from starcompass.outbound import MASK, Outbound
from starcompass.ports import LLMError, RateLimited
from starcompass.services import Search
from starcompass.smart_search import SmartSearch, Superseded, parse_picks, wants_claude
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


class FakeSession:
    def __init__(self, lane, answers):
        self.lane, self.answers, self.closed = lane, list(answers), False

    def ask(self, text, timeout=8.0):
        self.lane.prompts.append(text)
        a = self.answers.pop(0)
        if callable(a):
            a = a()
        if isinstance(a, Exception):
            raise a
        return a

    def close(self):
        self.closed = True


class FakeLane:
    def __init__(self, *scripts):
        self.scripts, self.prompts, self.sessions, self.rested = list(scripts), [], 0, None

    def available(self):
        return self.rested is None

    def session(self):
        self.sessions += 1
        return FakeSession(self, self.scripts.pop(0))

    def rest(self, until):
        self.rested = until or -1


def parse(**kw):
    return json.dumps(dict(dict(keywords=["브랜드", "캠페인", "광고"], date_from=None, date_to=None, formats=[], categories=[]), **kw), ensure_ascii=False)


def seed(env):
    ing = env["ingest"]
    ids = dict(nike=ing.add_text("나이키 저스트 두 잇 광고 캠페인 30년"), lego=ing.add_text("레고 팬 커뮤니티로 브랜드 부활"),
               cook=ing.add_text("된장찌개 레시피 비율"), key=ing.add_text("배포 메모 토큰: abcd1234secret 브랜드 서버"),
               priv=ing.add_text("브랜드 연봉 협상 메모 비공개", private=True))
    return ids


def test_short_words_skip_claude():
    assert not wants_claude("사례") and not wants_claude("브랜드 사례")                # FR-S3
    assert wants_claude("작년에 저장한 브랜드 캠페인 사례") and wants_claude("광고 사례 있었나?") and wants_claude("예전 회의록 어디")
    assert parse_picks("3, 0, 7, 3, 99", 8) == [3, 0, 7] and parse_picks("없음", 5) == []


def test_parse_then_rerank_orders_and_folds_rest(env):
    ids = seed(env)
    lane = FakeLane([parse(), lambda: "1, 0"])
    sm = SmartSearch(env["store"], Search(env["store"]), lane, env["clock"], Outbound(env["store"]))
    r = sm.run("예전에 저장한 브랜드 캠페인 사례")
    got = [x["item"]["id"] for x in r["results"]]
    assert r["mode"] == "claude" and len(got) == 2 and set(got) <= {ids["nike"], ids["lego"], ids["key"]}
    assert {x["item"]["id"] for x in r["low"]} | set(got) >= {ids["nike"], ids["lego"]}
    assert [x["item"]["id"] for x in r["private"]] == [ids["priv"]]                    # 비공개는 따로
    rerank = lane.prompts[1]
    assert "연봉 협상" not in rerank and "abcd1234secret" not in rerank and "<후보>" in rerank   # 비공개·비밀값은 안 나감
    assert "오늘:" in lane.prompts[0] and "대분류:" in lane.prompts[0]


def test_date_and_format_filters(env):
    ids = seed(env)
    env["store"].backdate(ids["nike"], env["clock"].now() - 400 * 86400)                # 작년 것
    lane = FakeLane([parse(date_from="2025-11-01", date_to="2025-11-30"), lambda: "0, 1, 2"])
    r = SmartSearch(env["store"], Search(env["store"]), lane, env["clock"]).run("지난달 브랜드 캠페인 자료")
    assert ids["nike"] not in [x["item"]["id"] for x in r["results"] + r["low"]] and r["filters"] == ["2025-11-01 ~ 2025-11-30"]


def test_failures_fall_back_to_word_results(env):
    seed(env)
    lane = FakeLane([LLMError("8초 안에 답하지 않았어요")])
    r = SmartSearch(env["store"], Search(env["store"]), lane, env["clock"]).run("예전 브랜드 캠페인 사례")
    assert r["mode"] == "word" and "단어 검색" in r["note"] and r["results"]
    lane = FakeLane([parse(), RateLimited("limit", 123.0)])
    r = SmartSearch(env["store"], Search(env["store"]), lane, env["clock"]).run("예전 브랜드 캠페인 사례")
    assert r["mode"] == "word" and "한도" in r["note"] and lane.rested == 123.0
    r = SmartSearch(env["store"], Search(env["store"]), lane, env["clock"]).run("다른 브랜드 사례 있었나?")
    assert "쉬는 중" in r["note"] and lane.sessions == 1                               # 쉬는 동안 Claude 안 부름


def test_cache_ten_minutes(env):
    seed(env)
    lane = FakeLane([parse(), lambda: "0"], [parse(), lambda: "0"])
    sm = SmartSearch(env["store"], Search(env["store"]), lane, env["clock"])
    sm.run("예전 브랜드 캠페인 사례"); sm.run("예전 브랜드 캠페인 사례")
    assert lane.sessions == 1                                                          # FR-S11
    env["clock"].t += 601
    sm.run("예전 브랜드 캠페인 사례")
    assert lane.sessions == 2


def test_new_search_supersedes_old(env):
    seed(env)
    holder = {}

    def newer():                                                   # 첫 검색이 Claude를 기다리는 사이 새 검색이 옴
        holder["r"] = holder["sm"].run("레고 커뮤니티 부활 사례 있었나?")
        return parse()
    lane = FakeLane([newer, lambda: "0"], [parse(keywords=["레고"]), lambda: "0"])
    sm = holder["sm"] = SmartSearch(env["store"], Search(env["store"]), lane, env["clock"])
    with pytest.raises(Superseded):
        sm.run("예전 브랜드 캠페인 사례")
    assert holder["r"]["mode"] == "claude"                                             # 새 검색은 끝까지


def test_smart_endpoint(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert c.get("/f/search/smart", params={"q": "브랜드"}).status_code == 204     # 짧은 단어·Claude 없음
        app.state.ingest.add_text("나이키 광고 캠페인")
        app.state.smart.lane = FakeLane([parse(), lambda: "0"])
        html = c.get("/f/search/smart", params={"q": "예전 광고 캠페인 사례"}).text
        assert "Claude가 고름" in html and "나이키" in html


def test_answer_uses_claude_picks_and_cites_only_real(tmp_path):
    from starcompass.services import clean_cites
    assert clean_cites("레고 [2] 나이키 [5] 일정 [E1] [E3]", 3, 1) == "레고 [2] 나이키  일정 [E1] "

    class Ans:
        prompts = []

        def answer(self, system, prompt, on_text):
            Ans.prompts.append(prompt)
            return "레고 사례예요 [1] 그리고 [9]"
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False, answerer=Ans())
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        ing = app.state.ingest
        lego = ing.add_text("레고 팬 커뮤니티로 브랜드 부활")
        ing.add_text("브랜드 회의 메모 커뮤니티 운영")
        app.state.smart.lane = FakeLane([parse(keywords=["레고", "커뮤니티"]), lambda: "1"])
        q = "팬들이랑 회사를 살린 브랜드 커뮤니티 사례 정리해줘"
        jid = c.post("/api/ask", data={"q": q, "force": 1}).json()["id"]
        html = c.get(f"/f/answer/{jid}").text
    assert '<자료 번호="1"' in Ans.prompts[-1] and "레고" in Ans.prompts[-1].split('<자료 번호="1"')[1][:200]
    assert '<자료 번호="2"' not in Ans.prompts[-1]                       # Claude가 고른 것만 근거로
    assert "[9]" not in html and 'data-cite="1"' in html
