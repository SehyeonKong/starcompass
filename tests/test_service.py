"""늘 켜 두기(FR-M7): launchd plist 만들기·설치·상태, 켤 때 검사. 실제 launchctl은 가짜로."""
import os
import plistlib
import subprocess

import pytest

from starcompass import service
from starcompass.__main__ import main


def test_plist_runs_fixed_python_in_gui_session_and_restarts(tmp_path):
    d = service.make_plist(str(tmp_path / "data"), 8765, python="/repo/.venv/bin/python", root="/repo")
    assert d["ProgramArguments"] == ["/repo/.venv/bin/python", "-m", "starcompass", "--port", "8765", "--data", str(tmp_path / "data")]
    assert d["KeepAlive"] is True and d["RunAtLoad"] is True and d["ThrottleInterval"] >= 10
    assert d["LimitLoadToSessionType"] == "Aqua" and d["WorkingDirectory"] == "/repo"
    assert d["StandardErrorPath"].startswith(str(tmp_path / "data" / "logs"))
    path = d["EnvironmentVariables"]["PATH"].split(":")
    assert "/usr/bin" in path and (not service.find_claude() or os.path.dirname(service.find_claude()) in path)
    plistlib.dumps(d)                                                     # plist로 써짐


class FakeLaunchctl:
    def __init__(self):
        self.calls, self.loaded = [], False

    def __call__(self, *args):
        self.calls.append(args)
        out, rc = "", 0
        if args[0] == "bootstrap":
            self.loaded = True
        elif args[0] == "bootout":
            rc, self.loaded = (0 if self.loaded else 3), False
        elif args[0] == "print":
            rc = 0 if self.loaded else 113
            out = "\tstate = running\n\tpid = 4242\n\tlast exit code = (never exited)\n" if self.loaded else ""
        return subprocess.CompletedProcess(args, rc, out, "")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    f = FakeLaunchctl()
    monkeypatch.setattr(service, "_launchctl", f)
    monkeypatch.setattr(service, "agents_dir", lambda: str(tmp_path / "LaunchAgents"))
    monkeypatch.setenv("HOME", str(tmp_path))
    return f


def test_install_status_uninstall(tmp_path, fake):
    data = tmp_path / "StarcompassData"
    path = service.install(str(data), 8765)
    assert os.path.exists(path) and (data / "logs").is_dir()
    with open(path, "rb") as fh:
        assert plistlib.load(fh)["Label"] == service.LABEL
    assert [c[0] for c in fake.calls] == ["bootout", "print", "enable", "bootstrap"]   # 다 내려간 걸 보고 올림
    st = service.status()
    assert st == dict(installed=True, loaded=True, running=True, pid=4242, last_exit="(never exited)")
    assert service.uninstall() and not os.path.exists(path)
    assert service.status()["installed"] is False and service.uninstall() is False


def test_cli_install_refuses_synced_folder(tmp_path, fake, capsys):
    os.makedirs(tmp_path / "Desktop")
    assert main(["service", "install", "--data", str(tmp_path / "Desktop" / "d")]) == 2
    assert "바탕화면" in capsys.readouterr().err and not fake.calls


def test_start_checks_cover_sqlite_python_claude():
    names = " ".join(m for _, m in service.checks())
    assert "SQLite" in names and "Python" in names and "Claude" in names


def test_logs_rotate_and_launchd_log_trimmed(tmp_path):
    import logging
    logs = tmp_path / "logs"
    logs.mkdir()
    big = logs / "launchd.log"
    big.write_bytes(b"x" * 10 + b"\n" + b"y" * (service.LOG_BYTES + 10) + b"\nlast line\n")
    path = service.setup_logging(str(tmp_path), service=True)
    assert big.stat().st_size < 300 * 1024 and big.read_bytes().endswith(b"last line\n")      # 뒤쪽만 남김
    h = next(h for h in logging.getLogger().handlers if getattr(h, "_starcompass", False))
    assert h.maxBytes == service.LOG_BYTES and h.backupCount == service.LOG_KEEP and h.baseFilename == path
    assert not any(isinstance(x, logging.StreamHandler) and not hasattr(x, "baseFilename")
                   for x in logging.getLogger().handlers if getattr(x, "_starcompass", False))   # launchd면 stderr엔 안 씀
    logging.getLogger("starcompass").info("시험 줄")
    h.flush()
    assert "시험 줄" in open(path, encoding="utf-8").read()
    for x in [x for x in logging.getLogger().handlers if getattr(x, "_starcompass", False)]:
        logging.getLogger().removeHandler(x); x.close()


def test_install_with_phone_host(tmp_path, fake):
    data = tmp_path / "StarcompassData"
    assert main(["service", "install", "--data", str(data), "--allow-host", "mac.tail1234.ts.net"]) == 0
    with open(service.plist_path(), "rb") as fh:
        env = plistlib.load(fh)["EnvironmentVariables"]
    assert env["STARCOMPASS_ALLOWED_HOSTS"] == "mac.tail1234.ts.net" and env["STARCOMPASS_SERVICE"] == "1"
