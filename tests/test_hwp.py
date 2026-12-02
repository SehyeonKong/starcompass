"""한글 파일(SP-18): hwp 기록 읽기 조각 시험 + hwpx(zip·XML) 전체 시험. 실제 내 파일은 저장소에 넣지 않음."""
import struct
import zipfile

import pytest

from starcompass.adapters.extractors import BasicExtractor
from starcompass.adapters.hwp import HwpError, _para_text, _records, read_hwp, read_hwpx


def rec(tag: int, data: bytes) -> bytes:
    size = len(data)
    if size >= 0xFFF:
        return struct.pack("<I", tag | (0xFFF << 20)) + struct.pack("<I", size) + data
    return struct.pack("<I", tag | (size << 20)) + data


def wchars(*parts) -> bytes:
    out = b""
    for p in parts:
        out += struct.pack("<H", p) if isinstance(p, int) else p.encode("utf-16-le")
    return out


def test_para_text_skips_controls_and_keeps_tabs():
    ctrl = [11] + [0x6274, 0x6c62, 0, 0, 0, 0, 11]          # 확장 제어(표): 8 WCHAR 건너뜀
    data = wchars("보증금 ", *ctrl, "5천만 원", 9, *([0] * 7), "끝", 13)
    assert _para_text(data) == "보증금 5천만 원\t끝\n"


def test_records_with_big_size():
    big = "가" * 3000
    buf = rec(67, wchars("짧은 글")) + rec(66, b"\x00" * 10) + rec(67, wchars(big))
    got = [(t, len(d)) for t, d in _records(buf)]
    assert got == [(67, 8), (66, 10), (67, 6000)]


def make_hwpx(path, sections):
    ns = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        for i, body in enumerate(sections):
            z.writestr(f"Contents/section{i}.xml", f'<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="x" {ns}>{body}</hs:sec>')


def test_hwpx_paragraphs_and_tables_without_duplicates(tmp_path):
    p = tmp_path / "a.hwpx"
    make_hwpx(p, [
        '<hp:p><hp:run><hp:t>임대차 계약서</hp:t></hp:run></hp:p>'
        '<hp:p><hp:run><hp:t>표 앞 글</hp:t><hp:tbl><hp:tr><hp:tc><hp:subList>'
        '<hp:p><hp:run><hp:t>보증금</hp:t></hp:run></hp:p><hp:p><hp:run><hp:t>5천만<hp:tab/>원</hp:t></hp:run></hp:p>'
        '</hp:subList></hp:tc></hp:tr></hp:tbl></hp:run></hp:p>',
        '<hp:p><hp:run><hp:t>둘째 구역</hp:t></hp:run></hp:p>',
    ])
    text, method, _ = read_hwpx(str(p))
    assert method == "hwpx" and text.split("\n") == ["임대차 계약서", "표 앞 글", "보증금", "5천만\t원", "둘째 구역"]
    ex = BasicExtractor().extract_file(str(p), "계약.hwpx")
    assert ex.title == "임대차 계약서" and "둘째 구역" in ex.text


def test_not_really_hwp(tmp_path):
    p = tmp_path / "x.hwp"
    p.write_bytes(b"plain text")
    with pytest.raises(HwpError):
        read_hwp(str(p))
    ex = BasicExtractor().extract_file(str(p), "x.hwp")
    assert ex.method == "failed"
    q = tmp_path / "y.hwpx"
    q.write_bytes(b"PK\x03\x04broken")
    assert BasicExtractor().extract_file(str(q), "y.hwpx").method == "failed"
