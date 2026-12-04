"""백업(FR-M3, SRS §6.15, 결정 D16): 매일 맥 안 사본 + 암호 건 바깥 사본(iCloud Drive).

- 맥 안: 데이터 폴더 backups/YYYYmmdd-HHMM/ 에 DB(SQLite 온라인 백업, 켜 둔 채로도 안전) + 원본 파일(files/, 같은 디스크면
  하드 링크라 자리를 거의 안 씀 — 원본은 바뀌지 않으므로). 최근 7개(12/04 사용자: 14→7, DB 사본만 하루 약 9MB씩 늘어서).
- 바깥: 맥 안 백업 하나를 `hdiutil create -encryption AES-256 -stdinpass`로 암호 건 디스크 이미지 하나로 → 임시 이름으로 쓴 뒤
  옮김(iCloud가 반쯤 올린 상태로 깨지지 않게) → 최근 3개. 암호는 키체인에, 처음 한 번 화면에 보여 줌(사용자가 따로 적어 둠).
  사용자가 암호를 적어 두었다고 누르기 전엔 바깥 사본을 만들지 않음.
- 복원: 맥 안 백업 폴더나 .dmg(암호 필요)를 빈 폴더로 풀고 자료 수를 확인.
- 실패 알림: 서로 다른 날 3번 연달아 실패하면 맥 알림 한 번(FailWatch). 한 번이라도 되면 처음부터 다시 셈.
"""
from __future__ import annotations

import os
import secrets as _secrets
import shutil
import sqlite3
import subprocess
import tempfile
import time

LOCAL_KEEP = 7
OFFSITE_KEEP = 3
PASS_KEY = "backup_password"
FAIL_ALERT_DAYS = 3


def default_offsite() -> str:
    return os.environ.get("STARCOMPASS_OFFSITE_DIR") or os.path.expanduser(
        "~/Library/Mobile Documents/com~apple~CloudDocs/스타컴퍼스 백업")


def _copy_files(src: str, dst: str) -> int:
    n = 0
    for d, dirs, fs in os.walk(src):
        rel = os.path.relpath(d, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in fs:
            a, b = os.path.join(d, f), os.path.join(dst, rel, f)
            if os.path.islink(a):
                continue
            try:
                os.link(a, b)            # 같은 디스크: 자리 안 씀(원본은 바뀌지 않음)
            except OSError:
                shutil.copy2(a, b)
            n += 1
    return n


def local_backup(data_dir: str, now: float | None = None, keep: int = LOCAL_KEEP) -> dict:
    now = now or time.time()
    root = os.path.join(data_dir, "backups")
    name = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    tmp = os.path.join(root, f".{name}.part")
    final = os.path.join(root, name)
    os.makedirs(tmp, mode=0o700, exist_ok=True)
    with sqlite3.connect(os.path.join(data_dir, "starcompass.db")) as s, sqlite3.connect(os.path.join(tmp, "starcompass.db")) as d:
        s.backup(d)
    with sqlite3.connect(os.path.join(tmp, "starcompass.db")) as d:
        ok = d.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        items = d.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    if not ok:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("백업한 DB 검사(integrity_check)에 실패했어요")
    files = _copy_files(os.path.join(data_dir, "files"), os.path.join(tmp, "files")) if os.path.isdir(os.path.join(data_dir, "files")) else 0
    os.replace(tmp, final)
    gone = prune(root, keep)
    return dict(path=final, items=items, files=files, pruned=gone)


def backups(data_dir: str) -> list[str]:
    root = os.path.join(data_dir, "backups")
    if not os.path.isdir(root):
        return []
    return sorted((os.path.join(root, d) for d in os.listdir(root) if not d.startswith(".") and os.path.isdir(os.path.join(root, d))),
                  reverse=True)


def prune(root: str, keep: int) -> int:
    olds = sorted((d for d in os.listdir(root) if not d.startswith(".")), reverse=True)[keep:]
    for d in olds:
        shutil.rmtree(os.path.join(root, d), ignore_errors=True)
    return len(olds)


def password(secrets_store, create: bool = True) -> tuple[str | None, bool]:
    """(암호, 이번에 새로 만듦). 키체인(SecretStore)에 둠."""
    pw = secrets_store.get(PASS_KEY) if secrets_store else None
    if pw or not create or not secrets_store:
        return pw, False
    pw = "-".join(_secrets.token_urlsafe(6) for _ in range(3))
    secrets_store.set(PASS_KEY, pw)
    return pw, True


def image_mb(folder: str) -> int:
    """암호 이미지 크기(MB): 안에 들어갈 것 × 1.25 + 16MB. hdiutil이 -srcfolder로 어림하게 두면 암호를 걸 때 작게 잡아
    DB 70MB쯤부터 '남은 공간 없음'으로 실패함(12/03 회귀, 자료 2,000개). 압축(UDZO)하니 빈 곳은 결과 크기에 거의 안 들어감."""
    total = 0
    for root, _dirs, files in os.walk(folder):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return int(total * 1.25 / 1024 / 1024) + 16


def offsite_backup(local_dir: str, pw: str, offsite_dir: str | None = None, keep: int = OFFSITE_KEEP) -> dict:
    """맥 안 백업 하나 → 암호 건 .dmg 하나 → 바깥 폴더(최근 keep개)."""
    out = offsite_dir or default_offsite()
    os.makedirs(out, exist_ok=True)
    name = f"Starcompass-{os.path.basename(local_dir)}.dmg"
    with tempfile.TemporaryDirectory(prefix="sc-bk-") as t:
        tmp = os.path.join(t, name)
        r = subprocess.run(["hdiutil", "create", "-quiet", "-size", f"{image_mb(local_dir)}m", "-encryption", "AES-256", "-stdinpass",
                            "-srcfolder", local_dir, "-format", "UDZO", "-volname", "Starcompass", tmp],
                           input=pw.encode(), capture_output=True, timeout=1800)
        if r.returncode != 0:
            raise RuntimeError("암호 이미지를 만들지 못했어요: " + r.stderr.decode("utf-8", "replace")[-200:])
        part = os.path.join(out, name + ".part")
        shutil.copy2(tmp, part)                        # 임시 이름으로 다 쓴 뒤
        os.replace(part, os.path.join(out, name))      # 한 번에 바꿈
    dmgs = sorted((f for f in os.listdir(out) if f.startswith("Starcompass-") and f.endswith(".dmg")), reverse=True)
    for f in dmgs[keep:]:
        os.remove(os.path.join(out, f))
    return dict(path=os.path.join(out, name), size=os.path.getsize(os.path.join(out, name)), kept=min(len(dmgs), keep))


def restore(src: str, dst: str, pw: str | None = None) -> dict:
    """맥 안 백업 폴더 또는 .dmg를 빈 폴더 dst로. 자료 수를 돌려줌(맞는지 확인용)."""
    if os.path.exists(os.path.join(dst, "starcompass.db")):
        raise RuntimeError(f"{dst}에 이미 자료가 있어요. 빈 폴더에만 되살려요")
    os.makedirs(dst, mode=0o700, exist_ok=True)
    if src.endswith(".dmg"):
        if not pw:
            raise RuntimeError("암호가 필요해요")
        with tempfile.TemporaryDirectory(prefix="sc-mnt-") as mnt:
            r = subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-readonly", "-stdinpass", "-mountpoint", mnt, src],
                               input=pw.encode(), capture_output=True, timeout=300)
            if r.returncode != 0:
                raise RuntimeError("이미지를 열지 못했어요(암호가 틀렸을 수 있어요)")
            try:
                inner = next((os.path.join(mnt, d) for d in os.listdir(mnt) if os.path.exists(os.path.join(mnt, d, "starcompass.db"))), mnt)
                _restore_dir(inner, dst)
            finally:
                subprocess.run(["hdiutil", "detach", "-quiet", mnt], capture_output=True, timeout=120)
    else:
        _restore_dir(src, dst)
    with sqlite3.connect(os.path.join(dst, "starcompass.db")) as d:
        items = d.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        ok = d.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    return dict(dst=dst, items=items, ok=ok, files=sum(len(f) for _, _, f in os.walk(os.path.join(dst, "files"))))


def _restore_dir(src: str, dst: str) -> None:
    shutil.copy2(os.path.join(src, "starcompass.db"), os.path.join(dst, "starcompass.db"))
    if os.path.isdir(os.path.join(src, "files")):
        shutil.copytree(os.path.join(src, "files"), os.path.join(dst, "files"), dirs_exist_ok=True)


class FailWatch:
    """FR-M3: 매일 백업이 서로 다른 날 FAIL_ALERT_DAYS번 연달아 실패하면 맥 알림 한 번. 같은 날 여러 번 실패해도 하루로 셈.
    설정에 남김: backup_fail_days(실패한 날 'YYYY-MM-DD,…'), backup_fail_note(마지막 이유), backup_fail_alerted(알린 연속의 첫날)."""

    def __init__(self, store, notifier=None):
        self.store, self.notifier = store, notifier

    def ok(self) -> None:
        if self.store.get_setting("backup_fail_days", ""):
            self.store.set_setting("backup_fail_days", "")
            self.store.set_setting("backup_fail_note", "")

    def failed(self, now: float, reason: str) -> bool:
        """실패 기록. 이번에 알림을 보냈으면 True."""
        from datetime import datetime
        day = datetime.fromtimestamp(now).date().isoformat()
        days = [d for d in self.store.get_setting("backup_fail_days", "").split(",") if d]
        if day not in days:
            days.append(day)
        self.store.set_setting("backup_fail_days", ",".join(days))
        self.store.set_setting("backup_fail_note", reason[:160])
        if len(days) < FAIL_ALERT_DAYS or self.store.get_setting("backup_fail_alerted", "") == days[0] or not self.notifier:
            return False
        try:
            self.notifier.notify("스타컴퍼스 · 백업 실패", f"{len(days)}일째 백업이 안 됐어요: {reason[:80]}", "⚙ 백업에서 확인")
        except Exception:
            return False
        self.store.set_setting("backup_fail_alerted", days[0])
        return True

    def state(self) -> tuple[int, str]:
        days = [d for d in self.store.get_setting("backup_fail_days", "").split(",") if d]
        return len(days), self.store.get_setting("backup_fail_note", "")
