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


def test_inbox_private_folder(env):
    """받은 폴더 안 '비공개/'에 넣은 것은 비공개 자료로(Claude에 안 보냄)."""
    folder = env["tmp"] / "inbox"
    box = Inbox(str(folder), env["ingest"], env["clock"], downloader=lambda p: None)
    box.ensure()
    assert (folder / "비공개").is_dir()
    put(folder / "비공개", "진료 기록.txt", "혈압 120/80")
    put(folder / "비공개", "보험.pdf", b"%PDF-1.4 fake")
    put(folder, "공개 메모.txt", "합주 7시")
    box.scan()
    assert box.scan() == 3
    by_title = {i["title"]: i for i in env["store"].list(limit=10)}
    assert by_title["혈압 120/80"]["private"] and by_title["보험"]["private"]
    assert not by_title["합주 7시"]["private"]
    assert not os.listdir(folder / "비공개")                    # 다 '처리됨'으로


def test_inbox_does_not_take_same_file_twice_when_move_fails(env, monkeypatch):
    folder = env["tmp"] / "inbox"
    box = Inbox(str(folder), env["ingest"], env["clock"], downloader=lambda p: None)
    box.ensure()
    put(folder, "메모.txt", "옮기기 실패 시험")

    def broken_move(*a):
        raise PermissionError("iCloud가 잠금")
    monkeypatch.setattr(box, "_move", broken_move)
    box.scan()
    assert box.scan() == 1
    assert box.scan() == 0 and box.scan() == 0                 # 옮기지 못해도 다시 넣지 않음
    assert env["store"].counts()["total"] == 1
    put(folder, "메모.txt", "내용이 바뀐 새 메모")              # 크기가 바뀌면 새 파일로 봄
    box.scan()
    assert box.scan() == 1 and env["store"].counts()["total"] == 2


def test_inbox_waits_for_icloud_download(env):
    """아이폰 단축어 파일은 이름만 먼저 오고 내용은 iCloud에 있음 → 못 넣음으로 보내지 말고 내려받기 부탁 후 기다림."""
    folder = env["tmp"] / "inbox"
    asked, cloud = [], {"스타컴퍼스.txt"}
    box = Inbox(str(folder), env["ingest"], env["clock"], downloader=asked.append,
                dataless=lambda p: os.path.basename(p) in cloud)
    box.ensure()
    put(folder, "스타컴퍼스.txt", POST)
    assert box.scan() == 0 and box.scan() == 0
    assert len(asked) == 1                       # 30초 안에는 다시 부탁하지 않음
    env["clock"].t += 31
    box.scan()
    assert len(asked) == 2
    assert not os.path.exists(folder / "못 넣음")
    cloud.clear()                                # 내려받아짐
    assert box.scan() == 0                       # 크기 한 번 보고
    assert box.scan() == 1
    assert env["store"].list(limit=5)[0]["source_url"] == POST


def test_inbox_read_error_on_cloud_file_is_not_failure(env):
    """훑은 뒤 읽는 사이에 클라우드로 내려간 파일: 읽기 오류여도 못 넣음으로 보내지 않음."""
    folder = env["tmp"] / "inbox"
    asked, calls = [], []
    box = Inbox(str(folder), env["ingest"], env["clock"], downloader=asked.append,
                dataless=lambda p: calls.append(p) or len(calls) > 2)
    box.ensure()
    put(folder, "메모.txt", "합주 메모")
    os.chmod(folder / "메모.txt", 0)
    try:
        assert box.scan() == 0 and box.scan() == 0
    finally:
        os.chmod(folder / "메모.txt", 0o644)
    assert asked and not os.path.exists(folder / "못 넣음") and box.last["failed"] == 0
    assert os.path.exists(folder / "메모.txt")


def test_is_dataless_on_plain_file(tmp_path):
    from starcompass.inbox import is_dataless
    p = tmp_path / "a.txt"
    p.write_text("x")
    assert is_dataless(str(p)) is False and is_dataless(str(tmp_path / "없음")) is False


def test_inbox_scans_often_enough_for_five_seconds():
    """PRD §10 '받은 폴더로 넣은 파일은 5초 안에 카드': 크기가 두 번 같아야 넣으므로 최악 = 간격 × 2(12/03 회귀: 3초면 5.6초)."""
    from starcompass.inbox import SCAN_EVERY
    src = open(os.path.join(os.path.dirname(__file__), "..", "starcompass", "web", "app.py"), encoding="utf-8").read()
    assert SCAN_EVERY * 2 <= 3.5 and "stop.wait(SCAN_EVERY)" in src
