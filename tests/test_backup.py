"""백업(FR-M3·D16): 맥 안 사본(최근 14개)·암호 건 바깥 사본(hdiutil, 최근 3개)·빈 폴더로 되살리기."""
import os
import sys

import pytest
from fastapi.testclient import TestClient

from starcompass.backup import backups, local_backup, offsite_backup, restore
from starcompass.web.app import create_app
from tests.conftest import FakeClock, FakeFetcher


def filled(tmp_path):
    app = create_app(str(tmp_path / "data"), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        c.post("/api/text", data={"text": "합주 셋리스트"})
        c.post("/api/files", files=[("files", ("메모.md", "# 메모\n본문".encode(), "text/markdown"))])
    return app, str(tmp_path / "data")


def test_local_backup_keep_and_restore(tmp_path):
    app, data = filled(tmp_path)
    r = local_backup(data, 1_000_000.0)
    assert r["items"] == 2 and r["files"] == 1 and os.path.exists(os.path.join(r["path"], "starcompass.db"))
    for k in range(15):
        local_backup(data, 1_000_100.0 + k * 60, keep=14)
    assert len(backups(data)) == 14                                             # 최근 14개
    out = restore(backups(data)[0], str(tmp_path / "back"))
    assert out["items"] == 2 and out["ok"] and out["files"] == 1
    with pytest.raises(RuntimeError, match="빈 폴더"):
        restore(backups(data)[0], str(tmp_path / "back"))


@pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil은 맥")
def test_offsite_encrypted_image_and_restore(tmp_path):
    app, data = filled(tmp_path)
    r = local_backup(data)
    o = offsite_backup(r["path"], "test-pass-123", str(tmp_path / "icloud"))
    assert o["path"].endswith(".dmg") and o["size"] > 0
    with pytest.raises(RuntimeError, match="암호"):
        restore(o["path"], str(tmp_path / "x1"), "wrong")
    out = restore(o["path"], str(tmp_path / "x2"), "test-pass-123")
    assert out["items"] == 2 and out["ok"]


def test_backup_ui_password_once_then_on(tmp_path):
    app = create_app(str(tmp_path), fetcher=FakeFetcher(), clock=FakeClock(), background=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        assert "암호 만들기" in c.get("/f/backup").text
        assert c.post("/api/backups/offsite", data={"on": 1}).status_code == 400            # 암호 먼저
        html = c.post("/api/backups/password").text
        assert "다시 보여 주지 않아요" in html and "적어 뒀어요" in html
        html = c.post("/api/backups/offsite", data={"on": 1}).text
        assert "iCloud 암호 사본" in html and 'class="pw' not in html                         # 다시 안 보여 줌
        assert "1개 보관" in c.post("/api/backups/run").text
