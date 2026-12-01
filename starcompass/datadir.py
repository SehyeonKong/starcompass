"""데이터 폴더: 위치 검사(NFR-24), 한 폴더에 서버 하나(잠금), 옛 폴더(.proto-data)에서 옮기기.

데이터 폴더 하나(`~/StarcompassData`)만 복사하면 다른 맥으로 옮겨지게, 원본 파일 경로는 DB에 폴더 기준 상대 경로로 둔다(store).
"""
from __future__ import annotations

import fcntl
import os
import shutil
import sqlite3
import time

from .config import LEGACY_DIR

DB_NAME = "starcompass.db"
LOCK_NAME = ".lock"
MOVED_NAME = "MOVED.txt"
SKIP = {DB_NAME, DB_NAME + "-wal", DB_NAME + "-shm", LOCK_NAME, MOVED_NAME, "server.log"}   # server.log = 프로토타입 때 nohup 로그
# iCloud와 동기화되는 곳: SQLite가 동기화 중에 깨질 수 있음(이 맥은 바탕화면·문서도 iCloud 동기화 중)
SYNCED = (("Library/Mobile Documents", "iCloud Drive"), ("Desktop", "바탕화면"), ("Documents", "문서"))


class DataDirError(Exception):
    pass


def unsafe_reason(path: str) -> str | None:
    """iCloud Drive·바탕화면·문서 안이면 이유를, 괜찮으면 None. 바로가기(심볼릭 링크)도 따라가서 봄."""
    real = os.path.realpath(os.path.expanduser(path))
    home = os.path.realpath(os.path.expanduser("~"))
    for sub, label in SYNCED:
        d = os.path.join(home, sub)
        if real == d or real.startswith(d + os.sep):
            return (f"데이터 폴더({path})가 {label} 안이에요. iCloud 동기화가 DB를 깨뜨릴 수 있어서 시작하지 않아요. "
                    f"기본 위치 ~/StarcompassData를 쓰거나 다른 곳으로 옮겨 주세요")
    return None


class Lock:
    """한 데이터 폴더에 서버 하나만(같은 받은 폴더를 두 서버가 서로 가져가거나 DB를 같이 쓰지 않게). 프로세스가 끝나면 OS가 풀어 줌."""

    def __init__(self, folder: str):
        os.makedirs(folder, mode=0o700, exist_ok=True)
        self.path = os.path.join(folder, LOCK_NAME)
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pid = os.pread(self.fd, 32, 0).decode(errors="ignore").strip() or "?"
            os.close(self.fd)
            raise DataDirError(f"이 데이터 폴더를 쓰는 스타컴퍼스가 이미 켜져 있어요(pid {pid}). 먼저 꺼 주세요") from None
        os.ftruncate(self.fd, 0)
        os.pwrite(self.fd, str(os.getpid()).encode(), 0)

    def release(self) -> None:
        if self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
            os.close(self.fd)
            self.fd = None


def start_problem(data: str, default: str, legacy: str = LEGACY_DIR) -> str | None:
    """켜기 전에 확인: 위치가 위험하면, 또는 기본 폴더가 비었는데 옛 폴더에 자료가 남아 있으면(옮기기 전) 이유."""
    if r := unsafe_reason(data):
        return r
    same = os.path.realpath(data) == os.path.realpath(default)
    if same and not os.path.exists(os.path.join(data, DB_NAME)) and os.path.exists(os.path.join(legacy, DB_NAME)) \
            and not os.path.exists(os.path.join(legacy, MOVED_NAME)):
        return (f"옛 폴더({legacy})에 자료가 있어요. 빈 폴더로 켜지 않고 멈췄어요.\n"
                f"옮기기: .venv/bin/python -m starcompass migrate-data   (복사 → 검사, 옛 폴더는 그대로 남음)\n"
                f"옛 폴더로 계속 쓰기: --data {legacy}")
    return None


def _files(root: str) -> dict[str, int]:
    out = {}
    for d, dirs, fs in os.walk(root):
        dirs[:] = [x for x in dirs if x != "tmp"]
        for f in fs:
            p = os.path.join(d, f)
            if os.path.relpath(p, root) not in SKIP and not os.path.islink(p):
                out[os.path.relpath(p, root)] = os.path.getsize(p)
    return out


def migrate(src: str, dst: str) -> dict:
    """옛 데이터 폴더를 새 곳으로: DB는 SQLite 온라인 백업으로, 나머지 파일은 그대로 복사 → 자료 수·파일 수·크기·원본 경로 검사.
    옛 폴더는 지우지 않고 MOVED.txt만 남김(문제가 있으면 --data 옛 폴더로 바로 돌아갈 수 있게)."""
    src, dst = os.path.abspath(os.path.expanduser(src)), os.path.abspath(os.path.expanduser(dst))
    if not os.path.exists(os.path.join(src, DB_NAME)):
        raise DataDirError(f"옮길 자료가 없어요({src})")
    if os.path.exists(os.path.join(dst, DB_NAME)):
        raise DataDirError(f"새 폴더에 이미 자료가 있어요({dst}). 덮어쓰지 않아요")
    if r := unsafe_reason(dst):
        raise DataDirError(r)
    if os.path.realpath(dst).startswith(os.path.realpath(src) + os.sep):
        raise DataDirError("새 폴더가 옛 폴더 안에 있어요")
    lock_src = Lock(src)                     # 켜져 있는 서버가 있으면 여기서 멈춤
    made = not os.path.exists(dst)
    try:
        lock_dst = Lock(dst)
        try:
            os.chmod(dst, 0o700)
            for name in os.listdir(src):     # DB 말고 나머지(files·bin·ask …)
                if name in SKIP:
                    continue
                a, b = os.path.join(src, name), os.path.join(dst, name)
                if os.path.isdir(a) and not os.path.islink(a):
                    shutil.copytree(a, b, symlinks=True, ignore=shutil.ignore_patterns("tmp"), dirs_exist_ok=True)
                else:
                    shutil.copy2(a, b, follow_symlinks=False)
            with sqlite3.connect(os.path.join(src, DB_NAME)) as s, sqlite3.connect(os.path.join(dst, DB_NAME)) as d:
                s.backup(d)
            from .store import Store
            st = Store(os.path.join(dst, DB_NAME))   # 여는 김에 원본 경로를 새 폴더 기준 상대 경로로 고침
            report = _check(src, dst, st)
        finally:
            lock_dst.release()
    except BaseException:
        if made and os.path.isdir(dst):      # 실패하면 새로 만든 폴더는 지움(다시 옮길 수 있게). 옛 폴더는 그대로
            shutil.rmtree(dst)
        raise
    finally:
        lock_src.release()
    with open(os.path.join(src, MOVED_NAME), "w") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M')}에 {dst}로 옮겼어요. 이 폴더는 확인용으로 남겨 둔 것이라 지워도 돼요.\n")
    return report


TABLES = ("items", "contents", "enrichments", "categories", "events", "proposals", "notes", "field_overrides", "settings")


def _check(src: str, dst: str, st) -> dict:
    counts = {}
    with sqlite3.connect(os.path.join(src, DB_NAME)) as a, sqlite3.connect(os.path.join(dst, DB_NAME)) as b:
        for t in TABLES:
            n1 = a.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            n2 = b.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            if n1 != n2:
                raise DataDirError(f"{t} 수가 달라요: 옛 {n1} · 새 {n2}")
            counts[t] = n2
    fa, fb = _files(src), _files(dst)
    if missing := sorted(set(fa) - set(fb)):
        raise DataDirError(f"못 옮긴 파일 {len(missing)}개: {missing[:3]}")
    if diff := [k for k in fa if fa[k] != fb[k]]:
        raise DataDirError(f"크기가 다른 파일 {len(diff)}개: {diff[:3]}")
    lost = [it["id"] for it in st.list(limit=10**9, light=True) if it["file_path"] and not os.path.exists(it["file_path"])]
    outside = [it["id"] for it in st.list(limit=10**9, light=True)
               if it["file_path"] and not os.path.realpath(it["file_path"]).startswith(os.path.realpath(dst) + os.sep)]
    return dict(src=src, dst=dst, counts=counts, files=len(fb), bytes=sum(fb.values()), lost=lost, outside=outside)
