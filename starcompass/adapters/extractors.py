"""파일·웹페이지에서 제목·본문 꺼내기: txt·md·csv·html·pdf(+스캔 글자 인식)·사진·hwp·hwpx·doc·docx·rtf·odt(맥 textutil)."""
from __future__ import annotations

import html as htmllib
import os
import re
import shutil
import subprocess
import sys

from ..domain import IMAGE_EXTS, Extracted

TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log"}
HTML_EXTS = {".html", ".htm"}
# 맥 내장 textutil이 읽는 문서(설치 없음). 2026-12-01 이 맥에서 rtf·doc·odt, 11/24 docx 확인
TEXTUTIL_EXTS = {".doc", ".docx", ".rtf", ".rtfd", ".odt", ".wordml", ".webarchive"}
MAX_TEXT = 200_000


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "cp949", "euc-kr"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _meta(html: str, *names: str) -> str:
    for n in names:
        m = re.search(r'<meta[^>]+(?:property|name)=["\']' + re.escape(n) + r'["\'][^>]*content=["\']([^"\']*)', html, re.I) \
            or re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]*(?:property|name)=["\']' + re.escape(n), html, re.I)
        if m and m.group(1).strip():
            return htmllib.unescape(m.group(1).strip())
    return ""


def html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", html)
    text = htmllib.unescape(re.sub(r"<[^>]+>", " ", html))
    lines = [" ".join(l.split()) for l in text.splitlines()]
    return "\n".join(l for l in lines if l)[:MAX_TEXT]


OCR_MIN_CHARS = 20      # 쪽 글이 이보다 적으면 스캔된 쪽으로 보고 글자 인식(SRS §6.16)
OCR_MAX_PAGES = 30      # 글자 인식은 앞에서부터 이 쪽 수까지(인텔 맥에서 쪽당 1초 안팎, SP-19)


class BasicExtractor:
    def __init__(self, ocr=None, ocr_max_pages: int = OCR_MAX_PAGES):
        self.ocr = ocr   # 사진 글자 읽기(없으면 원본만 저장)
        self.ocr_max_pages = ocr_max_pages

    def extract_pdf(self, path: str, stem: str) -> Extracted:
        """쪽마다 글(pypdf). 글이 거의 없는 쪽(스캔)은 맥 PDFKit로 그려 글자 인식. 쪽 사이는 \\f(나중에 '3쪽' 위치용)."""
        import logging
        from pypdf import PdfReader
        logging.getLogger("pypdf").setLevel(logging.ERROR)     # 글꼴 경고(fontTools 없음)가 로그를 덮지 않게
        reader = PdfReader(path)
        if reader.is_encrypted:     # 빈 암호(보기만 잠근 것)면 열림, 진짜 암호면 안내
            try:
                ok = reader.decrypt("")
            except Exception:
                ok = 0
            if not ok:
                return Extracted(stem, "", "failed", "암호가 걸린 PDF라 글을 못 꺼냈어요(원본은 저장됨)")
        pages = []
        for page in reader.pages[:500]:
            try:
                pages.append((page.extract_text() or "").strip())
            except Exception:
                pages.append("")
        meta_title = ""
        try:
            meta_title = ((reader.metadata.title if reader.metadata else None) or "").strip()
        except Exception:
            pass
        empty = [i + 1 for i, t in enumerate(pages) if len(t) < OCR_MIN_CHARS]
        note, method = "", "pdf"
        if empty and self.ocr and hasattr(self.ocr, "read_pdf"):
            todo = empty[:self.ocr_max_pages]
            got = self.ocr.read_pdf(path, pages=todo)
            hit = 0
            for pno, txt in zip(todo, got):
                if len(txt) > len(pages[pno - 1]):
                    pages[pno - 1] = txt
                    hit += 1
            if hit:
                method = "pdf+ocr" if len(empty) < len(pages) else "ocr_pdf"
                note = f"글자 인식 {hit}쪽" + (f" · 앞 {self.ocr_max_pages}쪽까지만" if len(empty) > self.ocr_max_pages else "")
        text = "\f".join(pages)[:MAX_TEXT]          # 쪽 번호가 밀리지 않게 앞뒤 빈 쪽도 그대로
        locs = [f"{i + 1}쪽" for i in range(text.count("\f") + 1)]
        if not text.replace("\f", "").strip():
            note = note or ("글자가 없는 PDF(스캔본)" + ("" if self.ocr else " · 글자 인식이 꺼져 있음"))
        return Extracted(meta_title or stem, text, method, note, locs)

    def extract_pptx(self, path: str, stem: str) -> Extracted:
        """슬라이드마다: 제목·글상자·표·발표자 메모. 위치 '슬라이드 n'."""
        from pptx import Presentation
        prs = Presentation(path)
        parts, locs, first = [], [], ""
        for i, slide in enumerate(prs.slides, 1):
            lines = []
            for shape in slide.shapes:
                lines += _shape_text(shape)
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
                note = slide.notes_slide.notes_text_frame.text.strip()
                if note:
                    lines.append("[메모] " + note)
            if i == 1 and slide.shapes.title is not None and slide.shapes.title.has_text_frame:
                first = slide.shapes.title.text_frame.text.strip()
            parts.append("\n".join(x for x in lines if x.strip()))
            locs.append(f"슬라이드 {i}")
            if sum(len(p) for p in parts) > MAX_TEXT:
                break
        return Extracted(first[:60] or stem, "\f".join(parts)[:MAX_TEXT], "pptx", "", locs)

    def extract_xlsx(self, path: str, stem: str, max_rows: int = 2000, max_cols: int = 50) -> Extracted:
        """시트마다 행을 탭으로. 값만(수식 결과), 매크로는 안 읽음. 위치 \"시트 '이름'\"."""
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        parts, locs, total = [], [], 0
        try:
            for ws in wb.worksheets:
                rows = []
                for r, row in enumerate(ws.iter_rows(values_only=True, max_col=max_cols)):
                    if r >= max_rows:
                        rows.append(f"… {max_rows}행까지만")
                        break
                    cells = ["" if v is None else str(v) for v in row]
                    while cells and not cells[-1]:
                        cells.pop()
                    if cells:
                        rows.append("\t".join(cells))
                text = "\n".join(rows)
                parts.append(text)
                locs.append(f"시트 '{ws.title}'")
                total += len(text)
                if total > MAX_TEXT:
                    break
        finally:
            wb.close()
        return Extracted(stem, "\f".join(parts)[:MAX_TEXT], "xlsx", "", locs)

    def extract_html(self, html: str, url: str) -> Extracted:
        title = _meta(html, "og:title", "twitter:title")
        if not title:
            m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
            title = " ".join(htmllib.unescape(m.group(1)).split()) if m else ""
        desc = _meta(html, "og:description", "description")
        body = html_to_text(html)
        text = (desc + "\n" + body).strip() if desc and desc not in body else body
        return Extracted(title or url, text, "html")

    def extract_file(self, path: str, file_name: str) -> Extracted:
        stem, ext = os.path.splitext(file_name)
        ext = ext.lower()
        try:
            if ext in ZIP_EXTS and (why := zip_trouble(path)):
                return Extracted(stem, "", "failed", why)
            if ext in TEXT_EXTS:
                with open(path, "rb") as f:
                    text = _decode(f.read(MAX_TEXT * 2))[:MAX_TEXT]
                title = stem
                if ext in (".md", ".markdown"):
                    m = re.search(r"^#\s+(.+)$", text, re.M)
                    title = m.group(1).strip() if m else stem
                return Extracted(title, text, "text")
            if ext in HTML_EXTS:
                with open(path, "rb") as f:
                    return self.extract_html(_decode(f.read()), file_name)
            if ext in IMAGE_EXTS and self.ocr:
                text = self.ocr.read(path)[:MAX_TEXT]
                return Extracted(stem, text, "ocr", "" if text else "사진에서 글자를 찾지 못함")
            if ext in (".hwp", ".hwpx"):
                from .hwp import read_hwp, read_hwpx
                text, method, note = (read_hwp if ext == ".hwp" else read_hwpx)(path)
                first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
                title = first if first and len(first) <= 60 else stem
                return Extracted(title, text, method, note or ("" if text.strip() else "글이 없는 한글 문서"))
            if ext == ".pptx":
                return self.extract_pptx(path, stem)
            if ext in (".xlsx", ".xlsm"):
                return self.extract_xlsx(path, stem)
            if ext in TEXTUTIL_EXTS and textutil_ok():
                if not looks_like(path, ext):      # textutil은 모르는 내용을 글자로 읽어 버림 → 머리부터 확인
                    return Extracted(stem, "", "failed", "깨졌거나 이름과 형식이 다른 파일이에요(원본은 저장됨)")
                text = textutil_text(path)[:MAX_TEXT]
                first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
                title = first if first and len(first) <= 60 and ext != ".webarchive" else stem
                return Extracted(title, text, "textutil", "" if text.strip() else "글이 없는 문서")
            if ext == ".pdf":
                return self.extract_pdf(path, stem)
        except Exception as e:  # 깨진 파일도 저장은 됨
            return Extracted(stem, "", "failed", f"글을 꺼내지 못함: {type(e).__name__}")
        return Extracted(stem, "", "none", "이 형식은 아직 글을 꺼내지 않아요(원본은 저장됨, 이름·메모로 찾을 수 있어요)")


ZIP_EXTS = {".docx", ".pptx", ".xlsx", ".xlsm", ".hwpx", ".odt"}
ZIP_MAX_TOTAL = 400 * 1024 * 1024       # 풀었을 때 합
ZIP_MAX_RATIO = 200                     # 압축률(압축 폭탄은 수천 배)
ZIP_MAX_FILES = 20_000


def zip_trouble(path: str) -> str | None:
    """zip 묶음 문서(docx·pptx·xlsx·hwpx·odt)를 풀기 전에 압축 폭탄·깨진 파일인지 봄. 문제면 이유."""
    import zipfile
    if not zipfile.is_zipfile(path):
        return "깨졌거나 이름과 형식이 다른 파일이에요(원본은 저장됨)"
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
    except (zipfile.BadZipFile, OSError):
        return "깨진 파일이라 못 열었어요(원본은 저장됨)"
    total = sum(i.file_size for i in infos)
    packed = max(1, sum(i.compress_size for i in infos))
    if len(infos) > ZIP_MAX_FILES or total > ZIP_MAX_TOTAL or total / packed > ZIP_MAX_RATIO:
        return "풀면 지나치게 커지는 파일이라 열지 않았어요(압축 폭탄일 수 있음, 원본은 저장됨)"
    return None


MAGIC = {".docx": (b"PK\x03\x04",), ".odt": (b"PK\x03\x04",), ".doc": (b"\xd0\xcf\x11\xe0", b"{\\rtf"), ".rtf": (b"{\\rtf",),
         ".webarchive": (b"bplist",)}


def looks_like(path: str, ext: str) -> bool:
    """파일 머리가 그 형식인지(rtfd는 폴더 묶음이라 통과)."""
    want = MAGIC.get(ext)
    if not want or os.path.isdir(path):
        return True
    with open(path, "rb") as f:
        head = f.read(8)
    return any(head.startswith(m) for m in want)


def textutil_ok() -> bool:
    return sys.platform == "darwin" and shutil.which("textutil") is not None


def textutil_text(path: str, timeout: float = 60) -> str:
    """맥 내장 textutil로 글만. 매크로는 실행하지 않음(글로 바꾸기만)."""
    r = subprocess.run(["textutil", "-convert", "txt", "-stdout", "-encoding", "UTF-8", path], capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise ValueError((r.stderr or b"").decode("utf-8", "replace")[:200] or "textutil 실패")
    return r.stdout.decode("utf-8", "replace")


def _shape_text(shape) -> list[str]:
    """도형 하나의 글: 글상자·표(칸을 탭으로)·묶음 안 도형."""
    out = []
    if getattr(shape, "shape_type", None) == 6 and hasattr(shape, "shapes"):     # 묶음(GROUP)
        for s in shape.shapes:
            out += _shape_text(s)
        return out
    if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
        t = shape.text_frame.text.strip()
        if t:
            out.append(t)
    if getattr(shape, "has_table", False) and shape.has_table:
        for row in shape.table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                out.append("\t".join(cells))
    return out
