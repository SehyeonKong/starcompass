"""받은 폴더: 아이폰 단축어·Finder가 떨어뜨린 파일을 스타컴퍼스로 넣음.

- 기본 위치는 iCloud Drive/스타컴퍼스/받은 폴더 (맥이 꺼져 있어도 iCloud에 쌓였다가 켜지면 들어옴)
- 글·링크 파일(.txt .md .url .webloc)은 글/링크로, 그 밖(사진·PDF 등)은 파일로 넣음
- 다 쓴 파일은 '처리됨/'으로, 못 넣은 파일은 '못 넣음/'으로 옮김(지우지 않음)
- 아직 안 내려받은 iCloud 파일은 내려받기만 부탁하고 다음 번에 넣음: 옛 자리표시(.이름.icloud)와
  요즘 맥의 '이름은 있고 내용은 클라우드에만 있는' 파일(SF_DATALESS). 서버(launchd)는 그런 파일을 직접 읽으면
  OSError가 나서(12/02 아이폰 단축어 첫 시험) 읽기 전에 거름. 아이폰에서 넣은 파일은 대개 이 상태로 먼저 도착함
- 크기가 두 번 연속 같을 때만 넣음(쓰는 중인 파일 건드리지 않기)
- 받은 폴더 안 '비공개/'에 넣은 것은 비공개 자료로(Claude에 안 보냄, SRS FR-C19)
- 넣었는데 옮기지 못한 파일은 다시 넣지 않음(같은 자료가 3초마다 또 생기지 않게)
"""
from __future__ import annotations

import logging
import os
import plistlib
import re
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger("starcompass.inbox")

DONE_DIR, FAIL_DIR, PRIVATE_DIR = "처리됨", "못 넣음", "비공개"
TEXT_EXT = {".txt", ".md", ".text", ".url", ".webloc"}
MAX_TEXT = 1_000_000
MAX_FILE = 200 * 1024 * 1024
SF_DATALESS = getattr(stat, "SF_DATALESS", 0x40000000)
ASK_AGAIN = 30                           # 내려받기 부탁을 다시 하는 간격(초)
SCAN_EVERY = 1.5                         # 훑는 간격(초). 크기가 두 번 같아야 넣으니 도착 후 1.5~3초(PRD §10 '5초 안', 12/03 회귀:
                                         # 3초 간격이면 3.1~5.6초로 넘었음)
URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+", re.I)


def default_dir() -> str | None:
    cloud = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
    return os.path.join(cloud, "스타컴퍼스", "받은 폴더") if os.path.isdir(cloud) else None


def icloud_download(path: str) -> None:
    """iCloud 자리표시를 실제 파일로 내려받아 달라고 맥에 부탁(결과는 다음 훑기에서)."""
    try:
        subprocess.run(["brctl", "download", path], capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        pass


def is_dataless(path: str) -> bool:
    """이름만 있고 내용은 아직 iCloud에만 있는 파일인가(맥이 필요할 때 내려받는 파일)."""
    try:
        return bool(getattr(os.stat(path), "st_flags", 0) & SF_DATALESS)
    except OSError:
        return False


def read_link_file(name: str, data: bytes) -> str:
    """.webloc(plist)·.url(인터넷 바로가기)·글 파일 → 글."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".webloc":
        try:
            return str(plistlib.loads(data).get("URL", "")).strip()
        except Exception:
            pass
    text = data[:MAX_TEXT].decode("utf-8", errors="replace").lstrip("﻿").strip()
    if ext == ".url":
        m = re.search(r"^URL=(\S+)", text, re.M)
        if m:
            return m.group(1)
    return text


def split_link(text: str) -> tuple[str | None, str]:
    """글에 링크가 하나 있으면 (링크, 나머지 글). 인스타 공유처럼 '설명 + 링크'면 링크로 넣고 설명은 메모로."""
    urls = URL_IN_TEXT.findall(text)
    if len(urls) != 1:
        return None, text
    url = urls[0].rstrip(").,]")
    rest = " ".join(text.replace(urls[0], " ").split())
    return url, rest


@dataclass
class Inbox:
    folder: str
    ingest: object                       # Ingest (add_text·add_file·set_note)
    clock: object
    downloader: Callable[[str], None] = icloud_download
    dataless: Callable[[str], bool] = is_dataless
    asked: dict = field(default_factory=dict)  # 내려받기 부탁한 파일 → 부탁한 때
    seen: dict = field(default_factory=dict)   # 이름 → 지난번 크기
    stuck: dict = field(default_factory=dict)  # 넣었지만 옮기지 못한 파일 이름 → 크기(다시 넣지 않음)
    last: dict = field(default_factory=lambda: dict(at=None, n=0, failed=0))

    def ensure(self) -> None:
        os.makedirs(os.path.join(self.folder, PRIVATE_DIR), exist_ok=True)

    def scan(self) -> int:
        """한 번 훑어 넣을 수 있는 것을 넣고, 넣은 개수를 돌려줌."""
        if not os.path.isdir(self.folder):
            return 0
        n = 0
        now_seen = {}
        for sub, private in (("", False), (PRIVATE_DIR, True)):
            folder = os.path.join(self.folder, sub) if sub else self.folder
            if not os.path.isdir(folder) or os.path.islink(folder):
                continue
            for name in sorted(os.listdir(folder)):
                path = os.path.join(folder, name)
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                if name.startswith("."):
                    if name.endswith(".icloud"):
                        self.downloader(path)
                    continue
                key = os.path.join(sub, name)
                if self.dataless(path):
                    self._ask_download(path, key)
                    continue              # 내려받아지면 그때부터 크기 확인
                self.asked.pop(key, None)
                size = os.path.getsize(path)
                if self.stuck.get(key) == size:
                    continue              # 이미 넣었는데 옮기지 못한 파일
                now_seen[key] = size
                if self.seen.get(key) != size:
                    continue              # 처음 봤거나 아직 쓰는 중 → 다음 번에
                n += self._take(name, path, size, private, key)
                now_seen.pop(key, None)
        self.seen = now_seen
        if n:
            self.last.update(at=self.clock.now(), n=n)
        return n

    def _take(self, name: str, path: str, size: int, private: bool = False, key: str | None = None) -> int:
        try:
            if size > MAX_FILE:
                raise ValueError("파일이 너무 커요(200MB까지)")
            with open(path, "rb") as f:
                data = f.read()
            ext = os.path.splitext(name)[1].lower()
            if ext in TEXT_EXT:
                text = read_link_file(name, data)
                url, rest = split_link(text)
                if url:
                    iid = self.ingest.add_text(url, channel="inbox", private=private)
                    if rest:
                        self.ingest.set_note(iid, rest[:20000])
                else:
                    self.ingest.add_text(text, channel="inbox", private=private)
            else:
                self.ingest.add_file(name, data, channel="inbox", private=private)
        except Exception as e:
            if isinstance(e, OSError) and self.dataless(path):
                self._ask_download(path, key or name)   # 훑은 뒤에 클라우드로 내려간 경우: 실패 아님, 다음에
                return 0
            log.warning("받은 폴더 파일 하나 못 넣음(%s): %s", _masked(name), type(e).__name__)
            self.last["failed"] = self.last.get("failed", 0) + 1
            self._move_or_remember(path, name, FAIL_DIR, key or name, size)
            return 0
        self._move_or_remember(path, name, DONE_DIR, key or name, size)
        return 1

    def _ask_download(self, path: str, key: str) -> None:
        now = self.clock.now()
        if now - self.asked.get(key, float("-inf")) >= ASK_AGAIN:
            self.asked[key] = now
            self.downloader(path)

    def _move_or_remember(self, path: str, name: str, sub: str, key: str, size: int) -> None:
        try:
            self._move(path, name, sub)
        except Exception as e:   # 옮기지 못해도 다음 훑기에서 같은 파일을 또 넣지 않게 기억
            log.warning("받은 폴더 파일(%s)을 '%s'로 옮기지 못함(다시 넣지는 않음): %s", _masked(name), sub, type(e).__name__)
            self.stuck[key] = size

    def _move(self, path: str, name: str, sub: str) -> None:
        dest_dir = os.path.join(self.folder, sub)
        os.makedirs(dest_dir, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.clock.now()))
        dest = os.path.join(dest_dir, f"{stamp} {name}")
        i = 2
        while os.path.exists(dest):
            dest = os.path.join(dest_dir, f"{stamp} {i} {name}")
            i += 1
        shutil.move(path, dest)


def _masked(name: str) -> str:
    """로그에는 파일 이름을 남기지 않음(비공개 폴더일 수 있음, NFR-28): 첫 글자와 확장자만."""
    stem, ext = os.path.splitext(name or "")
    return (stem[:1] + "…" if stem else "…") + ext
