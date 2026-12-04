"""한 줄 요약 짧게(12/04 사용자: 자료 창 첫 줄은 '무엇에 대한 자료'인지만, 최대한 짧게. 자세한 건 '요약' 단추로).
정리 규칙(20자 안팎·3~5줄 안 만듦) + 자료 창(한 줄만) + 이미 있는 자료 다시 쓰기(미리보기 → 적용 → 한 번에 되돌리기)."""
from fastapi.testclient import TestClient

from starcompass import shorten
from starcompass.enrich_spec import SCHEMA, SYSTEM
from starcompass.ports import LLMError
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher
from tests.test_enrich import GOLDEN, FakeRunner, make_ingest


def test_enrich_rule_asks_for_short_noun_phrase_and_no_long_summary():
    assert "20자 안팎" in SYSTEM and "'~예요'·'~다'·마침표 없이" in SYSTEM
    assert "summary_long" not in SYSTEM and "summary_long" not in SCHEMA["properties"] and "summary_long" not in SCHEMA["required"]


def test_drawer_shows_only_the_one_line(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    env = dict(store=st, fetcher=FakeFetcher(), ingest=app.state.ingest, clock=FakeClock(), tmp=tmp_path)
    iid = make_ingest(env, FakeRunner(dict(GOLDEN, summary_short="FastAPI 응답 뒤 작업 메모"))).add_text("FastAPI 백그라운드\nadd_task로 붙이면 됨")
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        page = c.get(f"/f/item/{iid}").text
    assert '<p class="ai-one" aria-label="요약">FastAPI 응답 뒤 작업 메모</p>' in page
    assert "요청 처리 뒤에" not in page and "ai-sum" not in page          # 예전 3~5줄은 안 보임
    assert ">요약</button>" in page                                          # 자세한 건 '요약' 단추


class Batch:
    """FakeLLM: 받은 번호마다 정해진 한 줄(없으면 안 줌)."""
    def __init__(self, table, fail_first=False):
        self.table, self.fail, self.calls = table, fail_first, []

    def run_json(self, system, prompt, schema, model, timeout):
        self.calls.append(prompt)
        if self.fail:
            self.fail = False
            raise LLMError("시험 실패")
        ids = [int(ln.split("\t")[0]) for ln in prompt.splitlines() if ln[:1].isdigit()]
        return dict(data={"items": [{"id": i, "short": self.table[i]} for i in ids if i in self.table]}, sec=1.0)


def test_clean_keeps_noun_phrases_only():
    assert shorten.clean(" '된장 구입 장보기 메모.' ") == "된장 구입 장보기 메모"
    assert shorten.clean("프로젝트 개요") == "프로젝트 개요"                   # '요'로 끝나는 명사는 괜찮음
    assert shorten.clean("장보기 메모예요") == "" and shorten.clean("가" * 31) == ""


def test_preview_apply_revert(env):
    st, ing = env["store"], env["ingest"]
    a = ing.add_text("회의 메모\n다음 주 발표 준비")
    b = ing.add_text("장보기\n된장 사기")
    p = ing.add_text("비밀 메모\n비공개 내용", private=True)
    mine = ing.add_text("직접 고친 것\n내용")
    ing.set_summary(mine, "내가 쓴 요약")
    rows = {r["id"] for r in st.short_summary_targets()}
    assert {a, b} <= rows and p not in rows and mine not in rows             # 비공개·직접 고친 요약은 뺌

    before = {i: st.get(i)["summary"] for i in (a, b)}
    runner = Batch({a: "다음 주 발표 준비 회의 메모", b: "된장 구입 장보기 메모예요", mine: "덮어쓰면 안 됨"})
    changes = shorten.preview(st, runner, log=lambda s: None)
    assert [c["id"] for c in changes] == [a]                                 # 문장형 답('~예요')은 버림, 직접 고친 건 안 보냄
    assert "비공개 내용" not in runner.calls[0] and "비밀 메모" not in runner.calls[0]
    assert st.get(a)["summary"] == before[a]                                  # 미리보기는 안 바꿈

    r = shorten.apply(st, changes, now=2.0)
    assert r["n"] == 1 and st.get(a)["summary"] == "다음 주 발표 준비 회의 메모"
    st.revert(r["op_id"], now=3.0)                                            # 한 번에 되돌리기
    assert st.get(a)["summary"] == before[a]
    assert shorten.apply(st, [dict(changes[0], before="그 사이 바뀐 값")], now=4.0)["n"] == 0   # 그 사이 다시 정리됐으면 건너뜀


def test_failed_batch_is_skipped_not_fatal(env):
    st, ing = env["store"], env["ingest"]
    a = ing.add_text("메모 하나\n내용")
    out = shorten.preview(st, Batch({a: "메모 하나 내용"}, fail_first=True), log=lambda s: None)
    assert out == []                                                         # 실패한 묶음은 그대로 둠
