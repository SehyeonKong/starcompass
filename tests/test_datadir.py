import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

from starcompass.datadir import DataDirError, Lock, migrate, start_problem, unsafe_reason
from starcompass.domain import Extracted
from starcompass.store import Store
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def make_app(folder):
    return create_app(str(folder), fetcher=FakeFetcher(), clock=FakeClock(), background=False)


def fill(folder) -> dict:
    """자료(메모·파일)·일정·분류를 넣은 데이터 폴더."""
    with TestClient(make_app(folder), base_url="http://127.0.0.1:8765") as c:
        memo = c.post("/api/text", data={"text": "합주 셋리스트\n리허설 7시"}).json()["id"]
        f = c.post("/api/files", files=[("files", ("믹싱.md", "# 믹싱 메모\n컴프레서".encode(), "text/markdown"))]).json()["ids"][0]
        c.post("/api/events", data={"text": "내일 3시 합주", "day": ""})
        c.post("/api/categories", data={"name": "독서"})
    return dict(memo=memo, file=f)


def raw_path(folder, iid):
    with sqlite3.connect(os.path.join(folder, "starcompass.db")) as db:
        return db.execute("SELECT file_path FROM contents WHERE item_id = ?", (iid,)).fetchone()[0]


def test_file_paths_are_kept_relative_to_data_folder(tmp_path):
    ids = fill(tmp_path)
    rel = raw_path(tmp_path, ids["file"])
    assert not os.path.isabs(rel) and rel.startswith("files/")                 # 폴더를 통째로 옮겨도 그대로 맞음
    it = Store(str(tmp_path / "starcompass.db")).get(ids["file"])
    assert it["file_path"] == os.path.join(str(tmp_path), rel) and os.path.exists(it["file_path"])
    with TestClient(make_app(tmp_path), base_url="http://127.0.0.1:8765") as c:
        assert "컴프레서" in c.get(f"/items/{ids['file']}/original").text


def test_old_absolute_paths_are_fixed_when_opened(tmp_path):
    """저장소를 옮겨 옛 절대 경로가 틀린 DB: '…/files/…' 뒷부분이 이 폴더에 있으면 그걸로 이음."""
    st = Store(str(tmp_path / "starcompass.db"))
    os.makedirs(tmp_path / "files/2026/11")
    (tmp_path / "files/2026/11/a.md").write_text("내용")
    iid = st.create_item("file", 1.0, "drop")
    outside = "/somewhere/else/linked.md"
    other = st.create_item("file", 1.0, "drop")
    with st.conn() as db:
        db.execute("INSERT INTO contents(item_id, title, text, file_path) VALUES(?, 'a', '', ?)",
                   (iid, "/Users/x/dev/old-place/.proto-data/files/2026/11/a.md"))
        db.execute("INSERT INTO contents(item_id, title, text, file_path) VALUES(?, 'b', '', ?)", (other, outside))
    st2 = Store(str(tmp_path / "starcompass.db"))
    assert raw_path(tmp_path, iid) == "files/2026/11/a.md"
    assert st2.get(iid)["file_path"] == str(tmp_path / "files/2026/11/a.md")
    assert raw_path(tmp_path, other) == outside                                # 폴더 밖 파일은 그대로


def test_synced_folders_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    for sub in ("Desktop", "Documents", "Library/Mobile Documents/com~apple~CloudDocs"):
        os.makedirs(tmp_path / sub, exist_ok=True)
        assert unsafe_reason(str(tmp_path / sub / "StarcompassData"))
    os.symlink(tmp_path / "Desktop", tmp_path / "바로가기")
    assert unsafe_reason(str(tmp_path / "바로가기" / "data"))                    # 바로가기를 따라가서 봄
    assert unsafe_reason("~/StarcompassData") is None
    assert unsafe_reason(str(tmp_path / "DesktopNot")) is None                 # 이름만 비슷한 곳은 괜찮음


def test_start_refuses_empty_default_while_old_folder_has_data(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    legacy, new = tmp_path / "repo/.proto-data", tmp_path / "StarcompassData"
    fill(legacy)
    assert "옛 폴더" in start_problem(str(new), str(new), str(legacy))       # 빈 새 폴더로 켜지지 않음
    assert start_problem(str(legacy), str(new), str(legacy)) is None          # 옛 폴더를 직접 고르면 됨
    migrate(str(legacy), str(new))
    assert start_problem(str(new), str(new), str(legacy)) is None


def test_migrate_copies_checks_and_keeps_old_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    old, new = tmp_path / "old", tmp_path / "StarcompassData"
    ids = fill(old)
    (old / "bin").mkdir()
    (old / "bin/sc-ocr").write_bytes(b"\x00" * 10)
    r = migrate(str(old), str(new))
    assert r["counts"]["items"] == 2 and r["counts"]["events"] == 1 and r["files"] >= 2 and not r["lost"] and not r["outside"]
    assert (old / "starcompass.db").exists() and (old / "MOVED.txt").exists()   # 옛 폴더는 남김
    assert oct(os.stat(new).st_mode & 0o777) == "0o700"
    st = Store(str(new / "starcompass.db"))
    assert st.get(ids["file"])["file_path"].startswith(str(new) + os.sep)
    assert st.get(ids["memo"])["title"] == "합주 셋리스트"
    assert st.fts_ids("리허설") == {ids["memo"]}                                   # 검색 색인도 같이
    with pytest.raises(DataDirError, match="이미 자료"):
        migrate(str(old), str(new))                                            # 덮어쓰지 않음


def test_migrate_refuses_while_server_uses_old_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    fill(tmp_path / "old")
    lock = Lock(str(tmp_path / "old"))
    with pytest.raises(DataDirError, match="이미 켜져"):
        migrate(str(tmp_path / "old"), str(tmp_path / "new"))
    lock.release()
    assert not (tmp_path / "new/starcompass.db").exists()


def test_migrate_refuses_synced_target(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    fill(tmp_path / "old")
    with pytest.raises(DataDirError, match="바탕화면"):
        migrate(str(tmp_path / "old"), str(tmp_path / "Desktop/data"))


def test_one_server_per_data_folder(tmp_path):
    a = Lock(str(tmp_path))
    with pytest.raises(DataDirError, match=str(os.getpid())):
        Lock(str(tmp_path))
    a.release()
    Lock(str(tmp_path)).release()


def test_insta_cover_path_saved_relative(tmp_path):
    st = Store(str(tmp_path / "starcompass.db"))
    os.makedirs(tmp_path / "files/insta/1")
    p = tmp_path / "files/insta/1/a.jpg"
    p.write_bytes(b"x")
    iid = st.create_item("link", 1.0, "input", source_url="https://www.instagram.com/p/x/")
    st.save_content(iid, Extracted("t", "", "instagram"), 1.0, str(p), "표지.jpg", "image/jpeg", 1)
    assert raw_path(tmp_path, iid) == "files/insta/1/a.jpg"


def test_migrate_skips_old_server_log_and_cleans_up_on_failure(tmp_path, monkeypatch):
    import starcompass.datadir as dd
    monkeypatch.setenv("HOME", str(tmp_path))
    old, new = tmp_path / "old", tmp_path / "new"
    fill(old)
    (old / "server.log").write_text("옛 로그")
    real = dd._check
    monkeypatch.setattr(dd, "_check", lambda *a: (_ for _ in ()).throw(DataDirError("검사 실패")))
    with pytest.raises(DataDirError, match="검사 실패"):
        migrate(str(old), str(new))
    assert not new.exists() and not (old / "MOVED.txt").exists()            # 실패: 새 폴더 지움, 옛 폴더 그대로
    monkeypatch.setattr(dd, "_check", real)
    r = migrate(str(old), str(new))                                          # server.log가 있어도 됨
    assert r["counts"]["items"] == 2 and not (new / "server.log").exists()
