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
