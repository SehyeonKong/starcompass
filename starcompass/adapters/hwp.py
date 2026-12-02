"""한글 파일 글 꺼내기(SRS §6.16, SP-18). 설치: olefile(hwp). hwpx는 표준 zip+XML이라 설치 없음.

hwp(HWP 5.0, OLE): FileHeader의 속성(압축·암호·배포용) 확인 → BodyText/SectionN을 풀어(raw deflate) PARA_TEXT 기록만 읽음.
  표 안 글도 같은 기록이라 함께 나옴. 배포용(내용이 ViewText에 암호화)·암호 문서는 미리보기 글(PrvText, 앞 1KB 안팎)만.
hwpx: Contents/section*.xml의 글(t) 요소를 문단 순서대로.
매크로·스크립트는 읽지도 실행하지도 않음. 크기·쪽 수 제한은 호출하는 쪽(격리 프로세스)에서.
"""
from __future__ import annotations

import re
import struct
import zipfile
import zlib
from xml.etree import ElementTree as ET

MAX_TEXT = 200_000
PARA_TEXT = 67                         # HWPTAG_BEGIN(16) + 51
EXT_CTRL = {1, 2, 3, 11, 12, 14, 15, 16, 17, 18, 21, 22, 23}   # 확장 제어: 8 WCHAR 차지
INLINE_CTRL = {4, 5, 6, 7, 8, 9, 19, 20}                         # 인라인 제어: 8 WCHAR (9 = 탭)


class HwpError(Exception):
    pass


def _para_text(data: bytes) -> str:
    out, i, n = [], 0, len(data) // 2
    codes = struct.unpack(f"<{n}H", data[:n * 2])
    while i < n:
        c = codes[i]
        if c in EXT_CTRL or c in INLINE_CTRL:
            if c == 9:
                out.append("\t")
            i += 8
            continue
        if c in (10, 13):
            out.append("\n")
        elif c < 32:
            out.append(" " if c >= 24 else "")
        else:
            out.append(chr(c))
        i += 1
    return "".join(out)


def _records(buf: bytes):
    i, n = 0, len(buf)
    while i + 4 <= n:
        (h,) = struct.unpack_from("<I", buf, i)
        tag, size = h & 0x3FF, (h >> 20) & 0xFFF
        i += 4
        if size == 0xFFF:
            if i + 4 > n:
                return
            (size,) = struct.unpack_from("<I", buf, i)
            i += 4
        yield tag, buf[i:i + size]
        i += size


def read_hwp(path: str, max_bytes: int = 100 * 1024 * 1024) -> tuple[str, str, str]:
    """(글, 방법, 안내). 방법: hwp(본문) · hwp_preview(미리보기 글만) · failed."""
    import olefile
    if not olefile.isOleFile(path):
        raise HwpError("한글(hwp) 파일 형식이 아니에요")
    with olefile.OleFileIO(path) as ole:
        if not ole.exists("FileHeader"):
            raise HwpError("한글 파일 머리가 없어요")
        head = ole.openstream("FileHeader").read(256)
        if not head.startswith(b"HWP Document File"):
            raise HwpError("한글 파일 머리가 달라요")
        (props,) = struct.unpack_from("<I", head, 36)
        compressed, locked, distributed = bool(props & 1), bool(props & 2), bool(props & 4)
        preview = ""
        if ole.exists("PrvText"):
            preview = ole.openstream("PrvText").read(64 * 1024).decode("utf-16-le", "ignore").replace("\r", "").strip()
        if locked or distributed:
            why = "암호가 걸린 문서" if locked else "배포용 문서"
            return preview, "hwp_preview" if preview else "failed", f"{why}라 앞부분 미리보기 글만 읽었어요" if preview else f"{why}라 내용을 못 읽어요"
        sections = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText" and e[1].startswith("Section")),
                          key=lambda e: int(re.sub(r"\D", "", e[1]) or 0))
        parts, total = [], 0
        for e in sections:
            raw = ole.openstream(e).read(max_bytes)
            total += len(raw)
            if total > max_bytes:
                break
            if compressed:
                d = zlib.decompressobj(-15)
                raw = d.decompress(raw, max_bytes * 4)          # 압축 폭탄 막기: 풀린 크기 상한
            for tag, data in _records(raw):
                if tag == PARA_TEXT:
                    t = _para_text(data).strip()
                    if t:
                        parts.append(t)
            if sum(len(p) for p in parts) > MAX_TEXT:
                break
        text = "\n".join(parts)[:MAX_TEXT]
        if not text.strip() and preview:
            return preview, "hwp_preview", "본문을 못 읽어 미리보기 글만"
        return text, "hwp", ""


def read_hwpx(path: str, max_xml: int = 50 * 1024 * 1024) -> tuple[str, str, str]:
    if not zipfile.is_zipfile(path):
        raise HwpError("한글(hwpx) 파일 형식이 아니에요")
    with zipfile.ZipFile(path) as z:
        names = sorted((n for n in z.namelist() if re.match(r"(?i)Contents/section\d+\.xml$", n)),
                       key=lambda n: int(re.sub(r"\D", "", n.rsplit("/", 1)[1]) or 0))
        if not names:
            raise HwpError("hwpx 안에 본문이 없어요")
        parts, used = [], 0
        for n in names:
            info = z.getinfo(n)
            used += info.file_size
            if used > max_xml:                                   # 압축 폭탄 막기: 풀린 크기 합
                break
            root = ET.fromstring(z.read(n))
            for p in root.iter():
                if _local(p.tag) == "p":
                    line = _own_text(p).strip()
                    if line:
                        parts.append(line)
        return "\n".join(parts)[:MAX_TEXT], "hwpx", ""


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _own_text(p) -> str:
    """문단 자기 글만: 안에 든 문단(표 칸·글상자)은 따로 세므로 건너뜀."""
    buf = []

    def rec(e):
        for ch in e:
            name = _local(ch.tag)
            if name == "p":
                continue
            if name == "t":
                buf.append(ch.text or "")
                for sub in ch:                        # <t>글<tab/>글</t>
                    buf.append("\t" if _local(sub.tag) == "tab" else "")
                    buf.append(sub.tail or "")
            else:
                rec(ch)
    rec(p)
    return "".join(buf)
