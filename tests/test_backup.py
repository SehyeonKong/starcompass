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
        assert "iCloud 사본 꺼짐" in c.get("/f/backup").text and "/api/backups/password" in c.get("/f/backup").text
        assert c.post("/api/backups/offsite", data={"on": 1}).status_code == 400            # 암호 먼저
        html = c.post("/api/backups/password").text
        assert "다시 보여 주지 않아요" in html and "적어 뒀어요" in html
        html = c.post("/api/backups/offsite", data={"on": 1}).text
        assert "암호 건 사본" in html and 'class="pw' not in html                         # 다시 안 보여 줌
        assert "1개 보관" in c.post("/api/backups/run").text


def test_encrypted_image_is_sized_from_contents(tmp_path):
    """hdiutil 어림에 맡기면 DB 70MB쯤부터 '남은 공간 없음'(12/03 회귀, 자료 2,000개) → 들어갈 것 × 1.25 + 16MB로 직접 정함."""
    import inspect
    from starcompass import backup
    d = tmp_path / "bk"
    (d / "files").mkdir(parents=True)
    with open(d / "starcompass.db", "wb") as f:
        f.truncate(80 * 1024 * 1024)            # 큰 DB 흉내(성긴 파일이라 디스크는 안 씀)
    (d / "files" / "a.pdf").write_bytes(b"x" * 1000)
    assert backup.image_mb(str(d)) >= 80 * 1.25 + 16
    assert backup.image_mb(str(tmp_path / "empty")) == 16
    assert '"-size", f"{image_mb(local_dir)}m"' in inspect.getsource(backup.offsite_backup)


def test_backup_alerts_after_three_failed_days(tmp_path, monkeypatch):
    """FR-M3: 서로 다른 날 3번 연달아 실패하면 맥 알림 한 번(같은 날 여러 번은 하루), 되면 처음부터. ⚙에 'n일째 실패'."""
    import starcompass.backup as bk
    from tests.test_assistant import FakeNotifier
    clock, note = FakeClock(), FakeNotifier()
    app = create_app(str(tmp_path / "data"), fetcher=FakeFetcher(), clock=clock, background=False, notifier=note)
    real = bk.local_backup

    def broken(*a, **k):
        raise OSError("디스크가 꽉 참")
    with TestClient(app, base_url="http://127.0.0.1:8765") as c:
        monkeypatch.setattr(bk, "local_backup", broken)
        for day in range(2):
            assert c.post("/api/backups/run").status_code == 500
            assert c.post("/api/backups/run").status_code == 500          # 같은 날 두 번째는 하루로
            clock.t += 86400
        assert note.sent == [] and "2일째 실패" in c.get("/f/backup").text and "디스크가 꽉 참" in c.get("/f/backup").text
        c.post("/api/backups/run")
        assert len(note.sent) == 1 and "3일째" in note.sent[0][2]
        clock.t += 86400
        c.post("/api/backups/run")
        assert len(note.sent) == 1                                           # 같은 연속은 한 번만
        monkeypatch.setattr(bk, "local_backup", real)
        html = c.post("/api/backups/run").text
        assert "실패" not in html                                            # 되면 처음부터
        monkeypatch.setattr(bk, "local_backup", broken)
        for day in range(3):
            clock.t += 86400
            c.post("/api/backups/run")
        assert len(note.sent) == 2                                           # 새 연속은 다시 알림
