"""프로젝트 현황 문서(tools/project_status.py): Claude 메모 → Haiku 현황 → 스타컴퍼스 문서 하나를 제자리에서 고침."""
import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import project_status as ps  # noqa: E402

from starcompass.web.app import create_app  # noqa: E402
from tests.conftest import FakeClock, FakeFetcher  # noqa: E402


class Fake:
    def __init__(self):
        self.calls = []

    def run_json(self, system, prompt, schema, model, timeout):
        self.calls.append(prompt)
        return {"data": {"body": f"## 무엇\n시험 프로젝트\n## 어디까지 됐나\n- 구현 중 ({len(self.calls)}번째)"},
                "sec": 3.2, "cost": 0.004, "usage": {"input": 900, "output": 300, "cache_read": 0}}


@pytest.fixture
def server(tmp_path):
    app = create_app(str(tmp_path / "data"), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield app, f"http://127.0.0.1:{port}"
    srv.should_exit = True
    t.join(5)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    mem = tmp_path / "memory"
    mem.mkdir()
    monkeypatch.setattr(ps, "MEMORY", mem)
    monkeypatch.setattr(ps, "CONFIG", tmp_path / "cfg" / "ps.json")
    monkeypatch.setattr(ps, "DEFAULT", {"시험": ["project_t.md"]})
    (mem / "project_t.md").write_text("---\nname: t\n---\n시험 메모 v1\n## 현황\n- 로그인 완성\n", encoding="utf-8")
    return mem


def test_create_then_skip_then_update_in_place(server, setup):
    app, url = server
    cfg = ps.load()
    cfg["url"] = url
    fake = Fake()
    assert ps.sync(cfg, "시험", fake, log=lambda s: None) == "new"
    iid = cfg["projects"]["시험"]["item"]
    it = app.state.store.get(iid)
    assert it["kind"] == "doc" and it["title"] == "시험 프로젝트 현황" and "구현 중 (1번째)" in it["text"]
    assert "name: t" not in fake.calls[0] and "로그인 완성" in fake.calls[0]       # 앞머리 빼고 메모만

    assert ps.sync(ps.load(), "시험", fake, log=lambda s: None) == "same" and len(fake.calls) == 1   # 그대로면 AI 안 부름

    (setup / "project_t.md").write_text("시험 메모 v2\n## 현황\n- 결제 완성\n", encoding="utf-8")
    cfg = ps.load()
    assert ps.sync(cfg, "시험", fake, log=lambda s: None) == "updated"
    assert cfg["projects"]["시험"]["item"] == iid and "구현 중 (2번째)" in app.state.store.get(iid)["text"]   # 같은 자료를 고침
    assert any(o["kind"] for o in app.state.store.ops(item_id=iid))                                           # 고친 기록 남음(되돌리기)


def test_recreates_when_doc_was_deleted(server, setup):
    app, url = server
    cfg = ps.load()
    cfg["url"] = url
    ps.sync(cfg, "시험", Fake(), log=lambda s: None)
    old = cfg["projects"]["시험"]["item"]
    app.state.store.trash(old, 1.0)
    (setup / "project_t.md").write_text("바뀐 메모", encoding="utf-8")
    assert ps.sync(cfg, "시험", Fake(), log=lambda s: None) == "new" and cfg["projects"]["시험"]["item"] != old


def test_preview_writes_nothing(server, setup):
    app, url = server
    cfg = ps.load()
    cfg["url"] = url
    out = []
    assert ps.sync(cfg, "시험", Fake(), preview=True, log=out.append) == "preview"
    assert "시험 프로젝트 현황" in out[0] and "item" not in cfg["projects"]["시험"] and not ps.CONFIG.exists()
    fake = Fake()
    assert ps.sync(cfg, "시험", fake, log=lambda s: None) == "new" and fake.calls == []   # 승인 뒤엔 미리보기 글 그대로(AI 안 부름)
    assert "구현 중 (1번째)" in app.state.store.get(cfg["projects"]["시험"]["item"])["text"]


def test_server_down_is_quiet(setup, capsys):
    cfg = ps.load()
    cfg["url"] = "http://127.0.0.1:9"
    ps.save(cfg)
    assert ps.main(["sync", "시험"], runner=Fake()) == 0
    assert "서버가 꺼져" in capsys.readouterr().out


def test_secrets_are_masked_before_ai(setup):
    (setup / "project_t.md").write_text("키: sk-ant-api03-" + "a" * 40 + "\n현황", encoding="utf-8")
    fake = Fake()
    ps.summarize("시험", ps.memo(["project_t.md"]), fake)
    assert "sk-ant-api03-aaaa" not in fake.calls[0]


def test_haiku_call_counts_in_usage(server, setup):
    """도구가 직접 부른 Haiku도 ⚙ 사용량·5시간 예산(정리 줄)에 셈. 이상한 값은 거절."""
    app, url = server
    store = app.state.store
    before = store.ai_calls_since(0, lane="bg")
    cfg = ps.load()
    cfg["url"] = url
    ps.sync(cfg, "시험", Fake(), log=lambda s: None)
    assert store.ai_calls_since(0, lane="bg") == before + 1
    with store.conn() as db:
        row = db.execute("SELECT task, model, input_tokens, cost_usd FROM ai_calls ORDER BY id DESC LIMIT 1").fetchone()
    assert tuple(row) == ("tool_project_status", "haiku", 900, 0.004)
    assert ps.post(url, "/api/ai-calls", {"task": "Drop Table"})[0] == 400
