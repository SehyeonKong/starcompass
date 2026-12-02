"""이상한 파일 10종(D22): 깨진 파일·이름과 다른 형식·압축 폭탄·빈 파일·암호 PDF·시간 초과 — 서버는 멈추지 않고 원본은 남음."""
import io
import zipfile

import pytest

from starcompass.adapters.extractors import BasicExtractor, zip_trouble
from starcompass.adapters.isolated import IsolatedExtractor


def bomb(path, mb=30):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<x/>")
        z.writestr("ppt/slides/slide1.xml", b"\0" * (mb * 1024 * 1024))


def encrypted_pdf(path):
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    w.encrypt("secret-pass")
    with open(path, "wb") as f:
        w.write(f)


CASES = {
    "빈.docx": b"",
    "글자.pptx": b"just text pretending",
    "반쪽.xlsx": b"PK\x03\x04\x14\x00\x00\x00broken",
    "가짜.hwp": b"\xd0\xcf\x11\xe0 not really ole",
    "깨진.pdf": b"%PDF-1.4\n garbage",
    "이상한.rtf": b"\x00\x01\x02",
    "이진.txt": bytes(range(256)) * 10,
    "모름.xyz": b"\x7fELF",
}


@pytest.mark.parametrize("name", list(CASES))
def test_weird_files_never_crash(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(CASES[name])
    ex = BasicExtractor().extract_file(str(p), name)
    assert ex.title == name.rsplit(".", 1)[0] or ex.method in ("text",)
    assert ex.method in ("failed", "none", "text", "pdf") and isinstance(ex.text, str)


def test_zip_bomb_refused(tmp_path):
    p = tmp_path / "폭탄.pptx"
    bomb(p)
    assert "압축 폭탄" in zip_trouble(str(p))
    ex = BasicExtractor().extract_file(str(p), "폭탄.pptx")
    assert ex.method == "failed" and "압축 폭탄" in ex.note


def test_encrypted_pdf_explained(tmp_path):
    p = tmp_path / "잠김.pdf"
    encrypted_pdf(p)
    ex = BasicExtractor().extract_file(str(p), "잠김.pdf")
    assert ex.method == "failed" and "암호" in ex.note


def test_isolated_process_extracts_and_times_out(tmp_path):
    p = tmp_path / "메모.md"
    p.write_text("# 합주 셋리스트\n리허설 7시", encoding="utf-8")
    iso = IsolatedExtractor(BasicExtractor())
    ex = iso.extract_file(str(p), "메모.md")
    assert ex.method == "text" and ex.title == "합주 셋리스트" and "리허설" in ex.text
    slow = IsolatedExtractor(BasicExtractor(), timeout=0.01)
    ex = slow.extract_file(str(p), "메모.md")
    assert ex.method == "failed" and "멈췄어요" in ex.note and ex.title == "메모"
