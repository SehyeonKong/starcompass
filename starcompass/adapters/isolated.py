"""ContentExtractor 감싸기: 파일 글 꺼내기는 따로 떨어진 파이썬 프로세스에서, 시간 제한과 함께(SRS §6.16).
웹페이지(이미 받은 글)는 가벼워서 그대로."""
from __future__ import annotations

import json
import os
import subprocess
import sys

from ..config import ROOT
from ..domain import Extracted


class IsolatedExtractor:
    def __init__(self, inner, bin_dir: str | None = None, timeout: float = 600):   # 스캔 PDF 30쪽 글자 인식 ≈ 90초(D24)
        self.inner, self.bin_dir, self.timeout = inner, bin_dir, timeout
        self.ocr = getattr(inner, "ocr", None)          # 인스타 사진 글자 읽기 등은 그대로 씀

    def extract_html(self, html: str, url: str) -> Extracted:
        return self.inner.extract_html(html, url)

    def extract_file(self, path: str, file_name: str) -> Extracted:
        stem = os.path.splitext(file_name)[0]
        code = f"import sys; sys.path.insert(0, {ROOT!r}); from starcompass.extract_one import main; main()"
        try:
            # -I: 파이썬 바깥 설정·현재 폴더를 안 읽음, 빈 환경 + PATH(textutil·swiftc)만
            r = subprocess.run([sys.executable, "-I", "-c", code, path, file_name, self.bin_dir or ""], capture_output=True,
                               timeout=self.timeout, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.path.expanduser("~")})
        except subprocess.TimeoutExpired:
            return Extracted(stem, "", "failed", f"글 꺼내기가 {int(self.timeout)}초 넘게 걸려 멈췄어요(원본은 저장됨)")
        if r.returncode != 0:
            why = "메모리가 모자라" if r.returncode in (-9, 137) or b"MemoryError" in r.stderr else "글 꺼내다 멈춰"
            return Extracted(stem, "", "failed", f"{why} 못 꺼냈어요(원본은 저장됨)")
        try:
            d = json.loads(r.stdout.decode("utf-8"))
        except ValueError:
            return Extracted(stem, "", "failed", "글 꺼내기 결과를 읽지 못했어요")
        return Extracted(d["title"], d["text"], d["method"], d.get("note") or "", d.get("locs") or [])
