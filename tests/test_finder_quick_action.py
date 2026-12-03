"""Finder 빠른 동작 '스타컴퍼스에 넣기'(tools/finder_quick_action.py): 묶음 모양 + 스크립트가 진짜 서버에 올리는지."""
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
from pathlib import Path

import pytest
import uvicorn

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
import finder_quick_action as qa  # noqa: E402

from starcompass.web.app import create_app  # noqa: E402
from tests.conftest import FakeClock, FakeFetcher  # noqa: E402


def test_bundle_is_finder_quick_action(tmp_path):
    wf = qa.build(tmp_path, "http://127.0.0.1:9999")
    info = plistlib.loads((wf / "Contents/Info.plist").read_bytes())["NSServices"][0]
    assert wf.name == "스타컴퍼스에 넣기.workflow"
    assert info["NSMenuItem"]["default"] == "스타컴퍼스에 넣기"
    assert info["NSMessage"] == "runWorkflowAsService" and info["NSSendFileTypes"] == ["public.item"]
    doc = plistlib.loads((wf / "Contents/document.wflow").read_bytes())
    assert doc["workflowMetaData"]["workflowTypeIdentifier"] == "com.apple.Automator.servicesMenu"
    assert doc["workflowMetaData"]["serviceInputTypeIdentifier"] == "com.apple.Automator.fileSystemObject"
    params = doc["actions"][0]["action"]["ActionParameters"]
    assert params["shell"] == "/bin/zsh" and params["inputMethod"] == 1      # 고른 파일이 인자로
    assert "\nurl=http://127.0.0.1:9999\n" in params["COMMAND_STRING"]
    assert qa.build(tmp_path) == wf                                          # 다시 만들어도 됨(덮어씀)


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


def run(url, *files):
    sh = qa.script(url)
    r = subprocess.run(["/bin/zsh", "-c", sh, "qa", *map(str, files)], capture_output=True, text=True,
                       env={**os.environ, "SC_QA_ECHO": "1"}, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.skipif(not shutil.which("curl"), reason="curl 없음")
def test_script_uploads_to_server(server, tmp_path):
    app, url = server
    src = tmp_path / "src"
    src.mkdir()
    nfd = unicodedata.normalize("NFD", "발표 자료; 최종,v2.txt")          # 맥 파일 이름처럼 자모가 풀린 이름 + ; ,
    (src / nfd).write_text("네트워크 프로그래밍 발표 정리", encoding="utf-8")
    (src / "메모.md").write_text("# 회의 메모\n다음 주 금요일까지", encoding="utf-8")
    (src / "폴더").mkdir()
    msg = run(url, src / nfd, src / "메모.md", src / "폴더")
    assert msg == "2개 넣었어요 · 폴더 1개는 건너뜀"
    names = {it["file_name"] for it in app.state.store.list(limit=10)}
    assert "발표 자료; 최종,v2.txt" in names                               # 보통 한글(NFC)로, ; , 그대로
    assert (src / "메모.md").exists()                                        # 원본은 그대로
    assert run(url, src / "메모.md") == "1개는 이미 있어요"


def test_script_says_when_server_is_off(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]                                           # 닫힌 포트 = 꺼진 서버
    f = tmp_path / "a.txt"
    f.write_text("x")
    assert run(f"http://127.0.0.1:{port}", f) == "스타컴퍼스 서버가 꺼져 있어요"
    assert run(f"http://127.0.0.1:{port}") == "넣을 파일이 없어요"
