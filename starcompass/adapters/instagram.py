"""인스타 게시물·릴스 링크 → 설명글 + 사진(최대 10장). gallery-dl이 맥 크롬의 인스타 로그인 쿠키로 받음.

- 쿠키는 gallery-dl이 그때그때 크롬에서 읽음. 스타컴퍼스는 저장·기록·전송하지 않음.
- 내가 넣은 게시물만 하나씩, 앞 요청과 최소 간격을 두고 받음(계정 보호).
- 사진 파일은 인스타 CDN에서 바로 받음(추가 API 요청 없음).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlparse

POST_RE = re.compile(r"^/(?:[\w.]+/)?(p|reel|reels|tv)/([\w-]+)")
IMG_EXT = {"jpg", "jpeg", "png", "webp", "heic"}
MAX_IMAGES = 10
MAX_IMAGE_BYTES = 15 * 1024 * 1024


class InstaError(Exception):
    pass


def post_code(url: str) -> tuple[str, str] | None:
    """인스타 게시물 주소면 (종류, 코드). 'instagram.com/p/ABC/?igsh=…' → ('p', 'ABC')."""
    try:
        u = urlparse(url)
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    if not (host == "instagram.com" or host.endswith(".instagram.com")):
        return None
    m = POST_RE.match(u.path)
    return (m.group(1), m.group(2)) if m else None


def cdn_host(url: str) -> bool:
    u = urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host.endswith(".cdninstagram.com") or host.endswith(".fbcdn.net"))


def canonical(url: str) -> str:
    kind, code = post_code(url)
    return f"https://www.instagram.com/{'reel' if kind in ('reel', 'reels') else kind}/{code}/"


def parse_dump(out: str) -> dict:
    """gallery-dl -j 결과 → {author, caption, date, images:[url], video:bool}."""
    try:
        msgs = json.loads(out)
    except ValueError as e:
        raise InstaError("인스타 응답을 읽지 못함") from e
    post, images, video = {}, [], False
    for m in msgs if isinstance(msgs, list) else []:
        if not isinstance(m, list) or not m:
            continue
        if m[0] == -1:   # gallery-dl 오류 메시지
            raise InstaError(str((m[1] or {}).get("message") or "인스타가 내용을 주지 않음") if len(m) > 1 and isinstance(m[1], dict) else "인스타가 내용을 주지 않음")
        if m[0] == 2 and len(m) > 1 and isinstance(m[1], dict):
            post = post or m[1]
        elif m[0] == 3 and len(m) > 2 and isinstance(m[2], dict):
            meta = m[2]
            post = post or meta
            ext = str(meta.get("extension", "")).lower()
            if ext in IMG_EXT:
                images.append(m[1])
            else:
                video = True
                cover = meta.get("display_url") or meta.get("thumbnail")
                if isinstance(cover, str) and cover.startswith("https://"):
                    images.append(cover)
    if not post:
        raise InstaError("게시물을 찾지 못함(비공개·삭제됐거나 로그인이 필요)")
    return dict(author=str(post.get("username") or post.get("owner_username") or ""),
                fullname=str(post.get("fullname") or ""),
                caption=str(post.get("description") or post.get("caption") or "").strip(),
                date=str(post.get("date") or ""), images=images[:MAX_IMAGES], video=video)


@dataclass
class InstagramGalleryDl:
    binary: str
    browser: str = field(default_factory=lambda: os.environ.get("STARCOMPASS_INSTA_BROWSER", "chrome"))
    min_gap: float = 20.0
    timeout: float = 120.0
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _last: float = 0.0

    def handles(self, url: str) -> bool:
        return post_code(url) is not None and os.path.exists(self.binary)

    def fetch(self, url: str, out_dir: str) -> dict:
        """설명글·사진을 받아 out_dir에 사진을 저장. 돌려줌: author·caption·images(파일 경로)·video."""
        with self._lock:
            wait = self._last + self.min_gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                p = subprocess.run([self.binary, "--cookies-from-browser", self.browser, "-j", canonical(url)],
                                   capture_output=True, text=True, timeout=self.timeout, check=False,
                                   stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired as e:
                raise InstaError("인스타가 너무 오래 걸림") from e
            finally:
                self._last = time.monotonic()
        if p.returncode != 0 and not p.stdout.strip():
            first = (p.stderr or "").strip().splitlines()
            raise InstaError((first[-1] if first else "인스타에서 받지 못함")[:200])
        post = parse_dump(p.stdout)
        os.makedirs(out_dir, exist_ok=True)
        paths = []
        for i, src in enumerate(post["images"], 1):
            if not cdn_host(src):
                continue                  # 인스타 사진 서버 주소만 받음
            try:
                path = os.path.join(out_dir, f"{i:02d}.jpg")
                req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    if not cdn_host(r.geturl()):
                        continue      # 다른 곳으로 넘기면 받지 않음
                    data = r.read(MAX_IMAGE_BYTES + 1)
                if len(data) > MAX_IMAGE_BYTES:
                    continue
                with open(path, "wb") as f:
                    f.write(data)
                paths.append(path)
            except OSError:
                continue
        post["images"] = paths
        return post
