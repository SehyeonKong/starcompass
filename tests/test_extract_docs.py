"""문서 글 꺼내기: doc·docx·rtf·odt(맥 내장 textutil), 모르는 형식은 이름만(FR-C·§6.16)."""
import subprocess

import pytest

from starcompass.adapters.extractors import BasicExtractor, textutil_ok

pytestmark = pytest.mark.skipif(not textutil_ok(), reason="맥 textutil 필요")
@pytest.fixture
def docs(tmp_path):
    txt = tmp_path / "a.txt"
    txt.write_text("합주 셋리스트\n리허설 7시\n", encoding="utf-8")
    out = {}
    for ext in ("rtf", "doc", "docx", "odt"):
        p = tmp_path / f"a.{ext}"
        subprocess.run(["textutil", "-convert", ext, "-inputencoding", "UTF-8", str(txt), "-output", str(p)], check=True, capture_output=True)
        out["." + ext] = p
    return out


@pytest.mark.parametrize("ext", [".rtf", ".doc", ".docx", ".odt"])
def test_textutil_formats(docs, ext):
    ex = BasicExtractor().extract_file(str(docs[ext]), f"합주 메모{ext}")
    assert ex.method == "textutil" and "합주 셋리스트" in ex.text and "리허설 7시" in ex.text and ex.title == "합주 셋리스트"


def test_broken_doc_and_unknown_format_are_kept(tmp_path):
    bad = tmp_path / "x.docx"
    bad.write_bytes(b"not a zip")
    ex = BasicExtractor().extract_file(str(bad), "깨진 파일.docx")
    assert ex.method == "failed" and ex.title == "깨진 파일"
    odd = tmp_path / "y.sketch"
    odd.write_bytes(b"\x00\x01")
    ex = BasicExtractor().extract_file(str(odd), "디자인.sketch")
    assert ex.method == "none" and ex.title == "디자인" and "이름" in ex.note


class FakeOCR:
    def __init__(self):
        self.asked = []

    def read_pdf(self, path, pages=None, max_pages=30, per_page=15):
        self.asked.append(list(pages or []))
        return [f"{p}쪽 스캔 글: 임대차 계약 보증금" for p in pages]

    def read(self, path):
        return ""


def blank_pdf(path, n):
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(n):
        w.add_blank_page(width=595, height=842)
    with open(path, "wb") as f:
        w.write(f)


def test_scanned_pdf_pages_go_to_ocr_with_page_breaks(tmp_path):
    p = tmp_path / "scan.pdf"
    blank_pdf(p, 3)
    ocr = FakeOCR()
    ex = BasicExtractor(ocr).extract_file(str(p), "계약서 스캔.pdf")
    assert ocr.asked == [[1, 2, 3]] and ex.method == "ocr_pdf" and ex.note == "글자 인식 3쪽"
    assert ex.text.split("\f")[1].startswith("2쪽 스캔 글") and ex.title == "계약서 스캔"


def test_ocr_page_cap(tmp_path):
    p = tmp_path / "big.pdf"
    blank_pdf(p, 5)
    ocr = FakeOCR()
    ex = BasicExtractor(ocr, ocr_max_pages=2).extract_file(str(p), "큰 스캔.pdf")
    assert ocr.asked == [[1, 2]] and "앞 2쪽까지만" in ex.note and ex.text.count("\f") == 4


def test_pdf_without_ocr_says_so(tmp_path):
    p = tmp_path / "s.pdf"
    blank_pdf(p, 1)
    ex = BasicExtractor(None).extract_file(str(p), "s.pdf")
    assert ex.text == "" and "스캔본" in ex.note
