"""Claude 사용량 아끼기: 예산(AI-15) · 내가 Claude Code 쓰는 중이면 양보(AI-16) · 버전 바뀌면 확인 호출(AI-17).

큐(workqueue)의 hold(우선순위)로 붙음: 방금 저장한 것·다시 해 보기(P_NEW·P_RETRY)는 예산·양보와 상관없이 하고,
다시 정리·가져오기(P_REDO·P_IMPORT)만 미룸. 버전 확인이 실패하면 모든 정리를 멈추고 이유를 보임.
"""
from __future__ import annotations

import os
import re
import subprocess
import time
from typing import Callable

from .workqueue import P_REDO

WINDOW = 5 * 3600
DEFAULT_BUDGET = 100          # SP-17(12/01): 자료 100개 ≈ 9분
QUIET_AFTER = 5 * 60          # 내 Claude Code가 조용해진 뒤 이만큼 지나면 다시
BUSY_CPU = 2.0                # 30초 사이에 CPU를 이만큼 넘게 쓰면 '쓰는 중'


class Budget:
    def __init__(self, store, clock):
        self.store, self.clock = store, clock

    def limit(self) -> int:
        try:
            return max(0, int(self.store.get_setting("ai_budget_5h", str(DEFAULT_BUDGET))))
        except ValueError:
            return DEFAULT_BUDGET

    def used(self) -> int:
        return self.store.ai_calls_since(self.clock.now() - WINDOW, lane="bg")

    def left(self) -> int:
        return max(0, self.limit() - self.used())


def _cpu_seconds(s: str) -> float:
    """ps의 time 칸: [[일-]시:]분:초.xx → 초."""
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = [float(p) for p in s.split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return days * 86400 + sec


def ps_rows() -> list[tuple[int, int, float, str]]:
    out = subprocess.run(["ps", "-axo", "pid=,ppid=,time=,command="], capture_output=True, text=True, timeout=10).stdout
    rows = []
    for line in out.splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)\s+(\S+)\s+(.*)$", line)
        if m:
            try:
                rows.append((int(m.group(1)), int(m.group(2)), _cpu_seconds(m.group(3)), m.group(4)))
            except ValueError:
                continue
    return rows


def is_claude(cmd: str) -> bool:
    first = cmd.split()[0] if cmd.split() else ""
    return os.path.basename(first) == "claude" or "/claude/versions/" in first or "@anthropic-ai/claude-code" in cmd


class ClaudeActivity:
    """내가 Claude Code로 일하는 중인지(AI-16). 창만 열려 있는 건 '쓰는 중' 아님: 30초 사이 CPU를 쓴 claude가 있으면 쓰는 중.
    스타컴퍼스가 띄운 claude(내 자식 프로세스)는 뺌."""
    CHECK = 30

    def __init__(self, ps: Callable[[], list] = ps_rows, now: Callable[[], float] = time.time, me: int | None = None):
        self.ps, self.now, self.me = ps, now, me or os.getpid()
        self._cpu: dict[int, float] = {}
        self._checked = 0.0
        self._last_busy = 0.0

    def busy(self) -> bool:
        now = self.now()
        if now - self._checked >= self.CHECK:
            self._checked = now
            try:
                rows = self.ps()
            except Exception:
                rows = []
            children: dict[int, list[int]] = {}
            for pid, ppid, _, _ in rows:
                children.setdefault(ppid, []).append(pid)
            kids, stack = {self.me}, [self.me]      # 내 자손(스타컴퍼스가 띄운 claude -p)
            while stack:
                for c in children.get(stack.pop(), []):
                    if c not in kids:
                        kids.add(c)
                        stack.append(c)
            cpu = {}
            for pid, _, t, cmd in rows:
                if pid not in kids and is_claude(cmd):
                    cpu[pid] = t
                    if pid in self._cpu and t - self._cpu[pid] >= BUSY_CPU:
                        self._last_busy = now
            self._cpu = cpu
        return now - self._last_busy < QUIET_AFTER if self._last_busy else False


def make_hold(budget: Budget, activity: ClaudeActivity | None, check: Callable[[], str | None] = lambda: None):
    """큐의 hold: AI를 미룰 이유(없으면 None)."""
    def hold(priority: int) -> str | None:
        if bad := check():
            return bad                                    # 버전 확인 실패: 모두 멈춤
        if priority < P_REDO:
            return None
        if budget.left() <= 0:
            return f"예산을 다 씀(5시간에 {budget.limit()}번)"
        if activity and activity.busy():
            return "Claude Code를 쓰는 중이라 양보"
        return None
    return hold


class VersionCheck:
    """AI-17: Claude Code 버전이 바뀌면 짧은 정리 호출 1번으로 확인. 실패하면 정리를 멈추고 이유를 보임(1시간마다 다시)."""
    def __init__(self, store, version: Callable[[], str | None], probe: Callable[[], None]):
        self.store, self.version, self.probe = store, version, probe

    def problem(self) -> str | None:
        return self.store.get_setting("claude_check_fail") or None

    def run(self) -> str:
        v = self.version()
        if not v:
            self.store.set_setting("claude_check_fail", "Claude Code(claude)를 찾지 못했어요")
            return "찾지 못함"
        if self.store.get_setting("claude_check_ok") == v and not self.problem():
            return f"{v} 확인됨"
        try:
            self.probe()
        except Exception as e:
            msg = str(e)[:150]
            hint = " — 터미널에서 claude를 열어 로그인해 주세요" if re.search(r"(?i)login|auth|401|credential", msg) else ""
            self.store.set_setting("claude_check_fail", f"Claude 호출 확인 실패({v}): {msg}{hint}")
            return "확인 실패"
        self.store.set_setting("claude_check_ok", v)
        self.store.set_setting("claude_check_fail", "")
        return f"{v} 확인 통과"
