"""맥 캘린더 연결: 스타컴퍼스 달력 도우미(작은 맥 앱)를 통해 읽고 씀.

- 달력 권한은 이 도우미 앱('스타컴퍼스 달력')에만 받음. 터미널(iTerm 등)에 주면 거기서 도는 모든 프로그램이 달력을 보게 되니까.
- 도우미는 처음 쓸 때 Swift로 만들어 .proto-data/bin에 둠(설치 없음). 소스를 고치면 다시 만들고, 그땐 맥이 허용을 다시 물을 수 있음.
- 주고받는 글(일정 내용)은 잠깐 쓰는 파일로 넘기고 바로 지움.
"""
from __future__ import annotations

import json
import logging
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import threading

from ..ports import CalendarError

log = logging.getLogger("starcompass")
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mac_calendar.swift")
APP = "StarcompassCalendar.app"
EXE = "sc-calendar"
WHY = "아이폰(iCloud) 일정을 스타컴퍼스 달력에 보여 주고, 내가 넣거나 승인한 일정만 '스타컴퍼스' 달력에 넣어요. 다른 달력은 고치지 않아요."
INFO = {
    "CFBundleIdentifier": "local.starcompass.calendar",
    "CFBundleName": "스타컴퍼스 달력",
    "CFBundleDisplayName": "스타컴퍼스 달력",
    "CFBundleExecutable": EXE,
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1",
    "CFBundleShortVersionString": "0.1",
    "LSUIElement": True,                 # 독·메뉴 막대에 안 뜸
    "LSMinimumSystemVersion": "14.0",
    "NSCalendarsFullAccessUsageDescription": WHY,
    "NSCalendarsUsageDescription": WHY,
}


class MacCalendar:
    def __init__(self, bin_dir: str):
        self.app = os.path.join(os.path.abspath(bin_dir), APP)   # open -a는 전체 경로가 필요
        self.exe = os.path.join(self.app, "Contents", "MacOS", EXE)
        self.tmp = os.path.join(os.path.abspath(bin_dir), "tmp")
        self._lock = threading.Lock()
        self._broken = ""

    # ---- 도우미 만들기 ----
    def _ensure(self) -> None:
        if sys.platform != "darwin":
            raise CalendarError("맥에서만 돼요")
        if os.path.exists(self.exe) and os.path.getmtime(self.exe) >= os.path.getmtime(SRC):
            return
        if self._broken:
            raise CalendarError(self._broken)
        if not shutil.which("swiftc"):
            self._broken = "Swift(Xcode 명령줄 도구)가 없어 달력 도우미를 못 만들어요"
            raise CalendarError(self._broken)
        os.makedirs(os.path.dirname(self.exe), exist_ok=True)
        r = subprocess.run(["swiftc", "-O", SRC, "-o", self.exe], capture_output=True, text=True, timeout=300)
        if r.returncode != 0:
            log.warning("달력 도우미를 만들지 못함: %s", r.stderr[-400:])
            self._broken = "달력 도우미를 만들지 못했어요"
            raise CalendarError(self._broken)
        with open(os.path.join(self.app, "Contents", "Info.plist"), "wb") as f:
            plistlib.dump(INFO, f)
        subprocess.run(["codesign", "--force", "--sign", "-", self.app], capture_output=True, timeout=60, check=False)

    # ---- 부르기: open으로 띄워야 이 앱이 스스로 권한을 받음 ----
    def _call(self, cmd: str, payload: dict | None = None, timeout: float = 90) -> dict:
        with self._lock:
            self._ensure()
            os.makedirs(self.tmp, mode=0o700, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.tmp) as d:
                src, out = os.path.join(d, "in.json"), os.path.join(d, "out.json")
                with open(src, "w", encoding="utf-8") as f:
                    json.dump(payload or {}, f, ensure_ascii=False)
                try:
                    subprocess.run(["open", "-W", "-n", "-g", "-a", self.app, "--args", cmd, src, out],
                                   capture_output=True, timeout=timeout, check=False)
                except subprocess.TimeoutExpired as e:
                    raise CalendarError("달력 도우미가 답하지 않아요") from e
                try:
                    with open(out, encoding="utf-8") as f:
                        r = json.load(f)
                except (OSError, ValueError) as e:
                    raise CalendarError("달력 도우미가 답하지 않아요") from e
        if not r.get("ok"):
            raise CalendarError(str(r.get("error") or "달력 도우미 오류"))
        return r

    def status(self) -> str:
        try:
            return self._call("status", timeout=30)["status"]
        except CalendarError:
            return "unavailable"

    def request(self) -> str:
        """맥이 '캘린더 접근' 허용 창을 띄움. 사용자가 답할 때까지 기다림(최대 10분)."""
        return self._call("request", timeout=620)["status"]

    def calendars(self) -> list[dict]:
        return self._call("calendars")["calendars"]

    def events(self, start: float, end: float, exclude: list[str]) -> list[dict]:
        return self._call("events", dict(**{"from": start, "to": end}, exclude=exclude))["events"]

    def ensure_calendar(self, title: str, cal_id: str | None) -> dict:
        return self._call("ensure", dict(title=title, id=cal_id or ""))

    def apply(self, cal_id: str, ops: list[dict]) -> list[dict]:
        return self._call("apply", dict(calendar=cal_id, ops=ops), timeout=180)["results"]
