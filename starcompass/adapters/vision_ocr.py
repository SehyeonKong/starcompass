"""사진 속 글자 읽기: 맥 내장 Vision(설치 없음). 처음 쓸 때 Swift로 작은 실행 파일을 만들어 둠.
실제 서비스에선 맥 도우미의 VisionOCR이 같은 일을 함(SRS TextRecognizer)."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading

log = logging.getLogger("starcompass")
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vision_ocr.swift")


class VisionOCR:
    def __init__(self, bin_dir: str):
        self.bin = os.path.join(bin_dir, "sc-ocr")
        self._lock = threading.Lock()
        self._broken = False

    def _ensure(self) -> bool:
        with self._lock:
            if os.path.exists(self.bin) and os.path.getmtime(self.bin) >= os.path.getmtime(SRC):
                return True
            if self._broken or not shutil.which("swiftc"):
                return False
            os.makedirs(os.path.dirname(self.bin), exist_ok=True)
            r = subprocess.run(["swiftc", "-O", SRC, "-o", self.bin], capture_output=True, text=True, timeout=180)
            if r.returncode != 0:
                log.warning("글자 인식 도구를 만들지 못함: %s", r.stderr[-300:])
                self._broken = True
                return False
            return True

    def read_pdf(self, path: str, pages: list[int] | None = None, max_pages: int = 30, per_page: float = 15) -> list[str]:
        """스캔 PDF: 쪽마다 그려 읽음(1부터 센 쪽 번호). 돌려주는 목록은 pages 순서. 못 하면 []."""
        if not self._ensure():
            return []
        arg = "p" + ",".join(str(p) for p in pages) if pages else str(max_pages)
        n = len(pages) if pages else max_pages
        try:
            r = subprocess.run([self.bin, path, arg], capture_output=True, text=True, timeout=30 + per_page * n)
        except subprocess.TimeoutExpired:
            return []
        if r.returncode != 0:
            return []
        return [t.strip() for t in r.stdout.rstrip("\n").split("\f")]

    def read(self, path: str) -> str:
        if not self._ensure():
            return ""
        try:
            r = subprocess.run([self.bin, path], capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return ""
        return r.stdout.strip() if r.returncode == 0 else ""
