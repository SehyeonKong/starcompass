"""밖으로 나가는 글 거르기: 비밀값 가리기 골든(AI-18·FR-P20)과 비공개 자료 두 번째 겹(FR-G13)."""
import pytest
from fastapi.testclient import TestClient

from starcompass.outbound import MASK, GuardedAnswerer, GuardedRunner, Outbound, PrivateLeak, mask
from starcompass.ports import AnswerError
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher

# 가짜 키(실제 아님). 모양만 맞춤
KEYS = [
    "sk-ant-api03-" + "A1b2C3d4E5f6G7h8I9j0" * 3,
    "sk-proj-" + "abcDEF123456ghiJKL789012",
    "sk-" + "Zz9" * 12,
    "ghp_" + "a1B2" * 9,
    "gho_" + "Q" * 36,
    "github_pat_11ABCDEFG0123456789_abcdefghijklmnop",
    "AKIA" + "IOSFODNN7EXAMPLE",
    "ASIA" + "ABCDEFGHIJKLMNOP",
    "xoxb-123456789012-abcdefghijkl",
    "xoxp-0000-1111-2222-aaaa",
    "AIza" + "SyD-abcdefghijklmnopqrstuvwxyz123456",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    "glpat-" + "x" * 20,
    "hf_" + "AbCdEfGhIjKlMnOpQrStUv",
]
LABELED = ["password=hunter2!x", "token: abcd1234efgh", "API_KEY = 'zzzz9999'", "client_secret=s3cr3t-v4l",
           "비밀번호: qwer1234", "비번 = dlrjrkxdma", "토큰: abcd1234secret", "패스워드=hunter22", "API 키: zx98cv76"]
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA1234\nabcd\n-----END RSA PRIVATE KEY-----"


@pytest.mark.parametrize("k", KEYS)
def test_key_shapes_are_masked(k):
    out, n = mask(f"설정 메모\n키는 {k} 이거야.")
    assert k not in out and MASK in out and n == 1


@pytest.mark.parametrize("k", LABELED)
def test_labeled_values_are_masked(k):
    out, n = mask(f"서버 정보 {k} 끝")
    assert n == 1 and MASK in out and k.split()[-1].strip("'") not in out


def test_private_key_block():
    out, n = mask(f"키 파일\n{PEM}\n끝")
    assert "MIIE" not in out and out.count(MASK) == 1 and n == 1


@pytest.mark.parametrize("ok", [
    "task-force 회의", "sk-short", "ghp_abc", "AKIA만 쓰면 아무것도 아님", "eyJ로 시작하지만 점이 없음",
    "password policy는 회사 규칙", "token 개념 정리", "비밀번호를 잊었을 때 바꾸는 법", "desk-0123456789", "xoxb-short",
    "토큰 이코노미 정리", "API 키 발급 방법",
])
def test_similar_but_not_secret_unchanged(ok):
    assert mask(ok) == (ok, 0)


def test_private_content_never_leaves(env):
    st, ing = env["store"], env["ingest"]
    iid = ing.add_text("연봉 협상 메모: 올해 희망 연봉과 근거 정리", private=True)
    assert st.get(iid)["private"]
    ob = Outbound(st)
    with pytest.raises(PrivateLeak):
        ob.clean("<자료>연봉 협상 메모: 올해 희망 연봉과 근거 정리</자료>")
    assert ob.clean("공개 메모만 있는 글") == ["공개 메모만 있는 글"]

    sent = []

    class Inner:
        def answer(self, s, p, on_text):
            sent.append(p)
            return "ok"

        def run_json(self, s, p, schema, model, timeout):
            sent.append(p)
            return dict(data={})
    ga = GuardedAnswerer(Inner(), ob)
    with pytest.raises(AnswerError, match="비공개"):
        ga.answer("sys", "이 내용 정리해줘: 연봉 협상 메모: 올해 희망 연봉과 근거 정리", lambda t: None)
    ga.answer("sys", "내 키 " + KEYS[0], lambda t: None)
    GuardedRunner(Inner(), ob).run_json("sys", "토큰: " + KEYS[3], {}, "haiku", 10)
    assert len(sent) == 2 and all(MASK in p and KEYS[0] not in p and KEYS[3] not in p for p in sent)


def test_enrich_marks_has_secret_and_runner_gets_masked(tmp_path):
    from starcompass.adapters.claude_enricher import ClaudeEnricher
    from starcompass.adapters.rule_enricher import RuleEnricher
    from starcompass.enrich_spec import Spec
    from tests.test_enrich import GOLDEN
    seen = []

    class R:
        def run_json(self, system, prompt, schema, model, timeout):
            seen.append(prompt)
            return dict(data=GOLDEN, sec=0.1, usage={}, cost=0)
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    st = app.state.store
    app.state.ingest.enricher = ClaudeEnricher(GuardedRunner(R(), Outbound(st)), lambda: Spec(st.pairs(), []))
    app.state.ingest.fallback = RuleEnricher()
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        iid = c.post("/api/text", data={"text": "배포 메모\nOPENAI 키 " + KEYS[1] + " 저장"}).json()["id"]
    assert st.get(iid)["has_secret"] and KEYS[1] not in seen[0] and MASK in seen[0]
    assert KEYS[1] in (st.get(iid)["text"] or "")                                  # 원문은 맥에 그대로
