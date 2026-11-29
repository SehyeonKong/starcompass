"""받은 폴더: 아이폰 단축어·Finder가 떨어뜨린 파일을 넣기."""
import os
import plistlib

from fastapi.testclient import TestClient

from starcompass.inbox import Inbox, read_link_file, split_link
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher

POST = "https://www.instagram.com/p/ABC123/?igsh=xyz"


def put(folder, name, data):
    with open(os.path.join(folder, name), "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)


def test_split_link_and_link_files():
    assert split_link(POST) == (POST, "")
    assert split_link(f"깃 rebase 꿀팁 {POST}") == (POST, "깃 rebase 꿀팁")
    assert split_link("링크 없는 메모") == (None, "링크 없는 메모")
    assert split_link("https://a.com 와 https://b.com")[0] is None     # 둘 이상이면 메모로
    assert read_link_file("x.webloc", plistlib.dumps({"URL": POST})) == POST
    assert read_link_file("x.url", b"[InternetShortcut]\r\nURL=https://a.com/x\r\n") == "https://a.com/x"


def test_inbox_takes_files_once_they_stop_changing(env):
    folder = env["tmp"] / "inbox"
    asked = []
    box = Inbox(str(folder), env["ingest"], env["clock"], downloader=asked.append)
    box.ensure()
    put(folder, "텍스트.txt", f"깃 rebase 꿀팁\n{POST}\n")
    put(folder, "메모 2.txt", "합주 전에 베이스 게인 3으로")
    put(folder, "사진.png", b"\x89PNG\r\n\x1a\nfake")
    put(folder, ".큰 영상.mov.icloud", b"placeholder")
    put(folder, ".DS_Store", b"x")
    assert box.scan() == 0                       # 처음 본 파일은 쓰는 중일 수 있어 한 번 기다림
    assert asked and asked[0].endswith(".큰 영상.mov.icloud")   # 자리표시는 내려받기만 부탁
    assert box.scan() == 3
    items = env["store"].list(limit=10)
    link = next(i for i in items if i["source_url"] == POST)
    assert link["note"] == "깃 rebase 꿀팁"
    with env["store"].conn() as db:
        assert {r[0] for r in db.execute("SELECT channel FROM captures")} == {"inbox"}
    assert any(i["kind"] == "note" and "베이스 게인" in (i["text"] or "") for i in items)
    assert any(i["kind"] == "file" for i in items)
    left = sorted(os.listdir(folder))
    assert "텍스트.txt" not in left and "처리됨" in left            # 지우지 않고 '처리됨'으로
    assert len(os.listdir(folder / "처리됨")) == 3
    assert box.scan() == 0                       # 두 번 넣지 않음


def test_inbox_bad_file_goes_aside(env):
    folder = env["tmp"] / "inbox"
    box = Inbox(str(folder), env["ingest"], env["clock"], downloader=lambda p: None)
    box.ensure()
    put(folder, "빈.txt", "   ")
    box.scan(); box.scan()
    assert os.listdir(folder / "못 넣음") and box.last["failed"] == 1


def test_inbox_shows_in_settings(tmp_path):
    app = create_app(str(tmp_path / "d"), fetcher=FakeFetcher(), clock=FakeClock(), background=False, inbox_dir=str(tmp_path / "받은 폴더"))
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert "받은 폴더" in c.get("/").text
    app2 = create_app(str(tmp_path / "e"), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app2, base_url="http://127.0.0.1:8765") as c:
        assert 'id="inbox-open"' not in c.get("/").text              # 시험·폴더 없음 → 안 보임
