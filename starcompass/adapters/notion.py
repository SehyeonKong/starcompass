"""노션 공개 페이지(*.notion.site, notion.so) 본문 읽기.

노션 페이지는 화면을 자바스크립트로 그려서 HTML에는 제목·한 줄 소개뿐이다. 그래서 노션 화면이 쓰는 데이터 주소
(/api/v3/loadPageChunk, 로그인 없이 공개 페이지만)로 블록을 받아 글로 바꾼다.
- 비공식 주소라 노션이 바꾸면 깨질 수 있다. 실패하면 FetchError → 부르는 쪽은 보통 웹페이지 받기로 돌아간다.
- 보내는 것은 페이지 id뿐(쿠키·로그인 없음). 접속은 fetcher의 검사하는 연결(내부 주소 막기)을 그대로 쓴다.
- 토글 안처럼 첫 응답에 안 온 블록은 그 부모를 한 번 더 받아 채운다(요청 수 상한).
"""
from __future__ import annotations

import re
from typing import Callable
from urllib.parse import parse_qs, urlparse

from ..ports import FetchError

HEX32 = re.compile(r"([0-9a-f]{32})$", re.I)
UUID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.I)
MAX_CALLS = 15
MAX_CHARS = 200_000
HEAD = {"header": "# ", "sub_header": "## ", "sub_sub_header": "### ", "bulleted_list": "- ", "numbered_list": "1. ",
        "quote": "> ", "toggle": "▸ "}
MEDIA = {"image": "사진", "video": "영상", "file": "파일", "pdf": "PDF", "audio": "소리"}


def is_notion(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host.endswith(".notion.site") or host in ("notion.so", "www.notion.so")


def page_id(url: str) -> str | None:
    """주소에서 페이지 id(대시 있는 uuid). 미리보기 주소(?p=)를 먼저 봄."""
    p = urlparse(url)
    cands = parse_qs(p.query).get("p", []) + [p.path.rstrip("/").rsplit("/", 1)[-1]]
    for c in cands:
        m = UUID.search(c)
        if m:
            return m.group(1).lower()
        m = HEX32.search(c)
        if m:
            h = m.group(1).lower()
            return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"
    return None


def api_base(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return f"https://{host}/api/v3" if host.endswith(".notion.site") else "https://www.notion.so/api/v3"


def rich(prop) -> str:
    """노션 글 조각 [[글, [[꾸밈]]], ...] → 글. 링크는 글 뒤에 (주소), 날짜 언급은 날짜로."""
    out = []
    for seg in prop or []:
        if not seg or not isinstance(seg[0], str):
            continue
        text, marks = seg[0], (seg[1] if len(seg) > 1 and isinstance(seg[1], list) else [])
        if text == "‣":
            text = ""
            for m in marks:
                if m and m[0] == "d" and len(m) > 1 and isinstance(m[1], dict):
                    text = m[1].get("start_date") or ""
        for m in marks:
            if m and m[0] == "a" and len(m) > 1 and isinstance(m[1], str) and m[1].split("://", 1)[-1].rstrip("/") not in text:
                text = f"{text}({m[1]})" if text.strip() else m[1]
        out.append(text)
    return "".join(out)


def _val(rec: dict) -> dict:
    v = (rec or {}).get("value") or {}
    return v["value"] if isinstance(v.get("value"), dict) else v


class NotionReader:
    def __init__(self, post_json: Callable[[str, dict], dict], max_calls: int = MAX_CALLS):
        self.post_json = post_json
        self.max_calls = max_calls

    def handles(self, url: str) -> bool:
        return is_notion(url) and page_id(url) is not None

    def read(self, url: str) -> tuple[str, str]:
        """(제목, 본문 글). 못 읽으면 FetchError."""
        pid = page_id(url)
        if not pid:
            raise FetchError("노션 페이지 주소가 아니에요")
        blocks = self._load(api_base(url), pid)
        root = _val(blocks.get(pid, {}))
        if not root:
            raise FetchError("노션 페이지를 못 읽음(비공개일 수 있어요)")
        title = rich((root.get("properties") or {}).get("title")).strip() or "노션 페이지"
        lines: list[str] = []
        for c in root.get("content") or []:
            self._render(blocks, c, 0, lines)
        text = "\n".join(lines).strip()
        return title, text[:MAX_CHARS]

    # ---- 받기 ----
    def _load(self, base: str, pid: str) -> dict:
        blocks: dict = {}
        calls = [0]

        def chunk(bid: str) -> None:
            cursor: dict = {"stack": []}
            for n in range(5):
                if calls[0] >= self.max_calls:
                    return
                calls[0] += 1
                try:
                    d = self.post_json(f"{base}/loadPageChunk", {"pageId": bid, "limit": 100, "cursor": cursor,
                                                                 "chunkNumber": n, "verticalColumns": False})
                except FetchError:
                    if bid == pid:
                        raise
                    return
                if not isinstance(d, dict):
                    raise FetchError("노션 응답이 이상해요")
                blocks.update(((d.get("recordMap") or {}).get("block")) or {})
                cursor = d.get("cursor") or {}
                if not cursor.get("stack"):
                    return

        chunk(pid)
        tried = {pid}
        while calls[0] < self.max_calls:
            parent = self._missing_parent(blocks, pid, tried)
            if not parent:
                break
            tried.add(parent)
            chunk(parent)
        return blocks

    def _missing_parent(self, blocks: dict, pid: str, tried: set) -> str | None:
        stack, seen = [pid], set()
        while stack:
            bid = stack.pop()
            if bid in seen:
                continue
            seen.add(bid)
            v = _val(blocks.get(bid, {}))
            if bid != pid and v.get("type") == "page":
                continue                       # 하위 페이지 안으로는 안 들어감
            kids = v.get("content") or []
            if bid not in tried and any(k not in blocks for k in kids):
                return bid
            stack.extend(reversed(kids))
        return None

    # ---- 글로 바꾸기 ----
    def _render(self, blocks: dict, bid: str, depth: int, lines: list[str]) -> None:
        if len(lines) > 20_000:
            return
        v = _val(blocks.get(bid, {}))
        if not v or v.get("alive") is False:
            return
        t, props, fmt = v.get("type"), v.get("properties") or {}, v.get("format") or {}
        pad = "  " * depth
        title = rich(props.get("title"))
        kids = v.get("content") or []
        if t == "page":
            lines.append(f"{pad}📄 {title}")
            return                             # 하위 페이지는 제목만
        if t in ("collection_view", "collection_view_page"):
            lines.append(f"{pad}[데이터베이스]")
            return
        if t == "code":
            lang = rich(props.get("language")).lower()
            lines.append(f"{pad}```{'' if lang == 'plain text' else lang}")
            lines.extend(pad + ln for ln in title.splitlines())
            lines.append(f"{pad}```")
        elif t == "divider":
            lines.append(f"{pad}---")
        elif t == "to_do":
            done = rich(props.get("checked")).lower() == "yes"
            lines.append(f"{pad}- [{'x' if done else ' '}] {title}")
        elif t == "callout":
            icon = fmt.get("page_icon") if isinstance(fmt.get("page_icon"), str) and len(fmt.get("page_icon")) <= 4 else "💡"
            if title.strip():
                lines.append(f"{pad}{icon} {title}")
        elif t == "table":
            order = fmt.get("table_block_column_order") or []
            for k in kids:
                row = _val(blocks.get(k, {}))
                cells = row.get("properties") or {}
                cols = order or list(cells)
                lines.append(pad + " | ".join(rich(cells.get(c)).replace("\n", " ") for c in cols))
            return
        elif t in MEDIA:
            cap = rich(props.get("caption")).strip()
            if cap:
                lines.append(f"{pad}[{MEDIA[t]}] {cap}")
        elif t in ("bookmark", "embed"):
            link = rich(props.get("link")) or (fmt.get("display_source") or "")
            lines.append(f"{pad}{(title + ' ') if title else ''}{link}".rstrip())
        elif t in HEAD:
            if t.endswith("header") and lines and lines[-1].strip():
                lines.append("")
            lines.append(f"{pad}{HEAD[t]}{title}")
        elif title:
            lines.append(f"{pad}{title}")
        sub = depth + 1 if t in ("bulleted_list", "numbered_list", "to_do", "toggle", "quote") else depth
        for k in kids:
            self._render(blocks, k, sub, lines)
