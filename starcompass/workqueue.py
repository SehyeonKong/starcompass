"""정리 작업 큐(FR-P6, SRS §6.1): 우선순위 · 다시 해 보기 · 한도면 쉬기 · 일시정지·재개.

- 우선순위(작을수록 먼저): 0 방금 저장 · 1 다시 해 보기/켤 때 이어서 · 2 다시 정리(일괄) · 3 가져오기.
- 자료 하나를 꺼낼 때 AI를 써도 되는지 먼저 봄(멈춤·한도로 쉬는 중·예산·내 Claude Code 사용 중). 안 되면
  글 꺼내기·색인만 하고(단어 검색은 바로 됨) AI는 '기다림'으로 둠 → 막힌 게 풀리면 다시 넣음.
- 한도(RateLimited)를 만나면 그 자료를 다시 넣고 큐 전체가 쉼(다시 될 시각을 알면 그때까지, 모르면 30분).
"""
from __future__ import annotations

import heapq
import logging
import threading
from typing import Callable

from .ports import RateLimited

log = logging.getLogger("starcompass.queue")
P_NEW, P_RETRY, P_REDO, P_IMPORT = 0, 1, 2, 3
REST = 30 * 60
RETRY_AFTER = (10 * 60, 60 * 60, 6 * 3600)     # 실패한 정리를 다시 해 보는 간격(세 번까지)


class WorkQueue:
    def __init__(self, store, clock, process: Callable[..., None], on_fail: Callable[[int, Exception], None] | None = None,
                 hold: Callable[[int], str | None] | None = None):
        self.store, self.clock, self.process = store, clock, process
        self.on_fail = on_fail                     # 정리하다 멈춘 자료 표시(예외)
        self.hold = hold                           # 우선순위를 받아 AI를 미룰 이유(예산·사용 중), 없으면 None
        self._heap: list[tuple[int, int, int]] = []
        self._best: dict[int, int] = {}            # 큐에 있는 자료 → 우선순위
        self._seq = 0
        self._cv = threading.Condition()
        self.waiting: dict[int, int] = {}          # AI만 기다리는 자료 → 우선순위
        self.running: int | None = None
        self.rest_until = 0.0
        self.done = 0

    # ---- 넣기 ----
    def put(self, iid: int, priority: int = P_NEW) -> None:
        with self._cv:
            if iid in self._best and self._best[iid] <= priority:
                return
            self._best[iid] = priority
            self._seq += 1
            heapq.heappush(self._heap, (priority, self._seq, iid))
            self.waiting.pop(iid, None)
            self._cv.notify()

    def _pop(self) -> tuple[int, int] | None:
        with self._cv:
            while self._heap:
                pri, _, iid = heapq.heappop(self._heap)
                if self._best.get(iid) == pri:
                    del self._best[iid]
                    return iid, pri
            return None

    # ---- 멈춤·쉬기 ----
    @property
    def paused(self) -> bool:
        return self.store.get_setting("ai_paused", "0") == "1"

    def pause(self, on: bool) -> None:
        self.store.set_setting("ai_paused", "1" if on else "0")
        if not on:
            self.release()

    def why_hold(self, priority: int) -> str | None:
        if self.paused:
            return "멈춤"
        if self.clock.now() < self.rest_until:
            return "한도로 쉬는 중"
        return self.hold(priority) if self.hold else None

    def release(self) -> int:
        """막힌 게 풀렸으면 AI를 기다리던 자료를 다시 넣음."""
        back = [(i, p) for i, p in list(self.waiting.items()) if self.why_hold(p) is None]
        for iid, pri in back:
            self.put(iid, pri)
        return len(back)

    # ---- 하나 처리 ----
    def step(self) -> bool:
        got = self._pop()
        if not got:
            return False
        iid, pri = got
        hold = self.why_hold(pri)
        self.running = iid
        try:
            self.process(iid, ai=hold is None)
            it = self.store.get(iid)
            if hold and it and it["ai_state"] == "pending":
                self.waiting[iid] = pri
            self.done += 1
        except RateLimited as e:
            self.rest_until = e.until or (self.clock.now() + REST)
            log.warning("Claude 한도 → %s까지 쉼", self.rest_until)
            self.waiting[iid] = pri
        except Exception as e:   # 한 자료가 멈춰도 다른 자료는 계속
            log.exception("정리 실패 %s", iid)
            if self.on_fail:
                self.on_fail(iid, e)
        finally:
            self.running = None
        return True

    def drain(self) -> int:
        n = 0
        while self.step():
            n += 1
        return n

    def run_forever(self, stop: threading.Event, tick: float = 60) -> None:
        while not stop.is_set():
            if not self.step():
                with self._cv:
                    if not self._heap:
                        self._cv.wait(tick)
                self.release()

    def wake(self) -> None:
        with self._cv:
            self._cv.notify()

    # ---- 다시 해 보기 ----
    def retry_failed(self) -> int:
        """AI가 실패한 자료를 간격을 두고 세 번까지 다시 넣음(예약 작업이 10분마다 부름)."""
        now, n = self.clock.now(), 0
        with self.store.conn() as db:
            rows = db.execute("SELECT id, ai_tries, updated_at FROM items WHERE ai_state = 'failed' AND ai_tries < ?",
                              (len(RETRY_AFTER),)).fetchall()
        for r in rows:
            if now - r["updated_at"] >= RETRY_AFTER[r["ai_tries"] - 1 if r["ai_tries"] else 0]:
                self.store.set_state(r["id"], now, ai_state="pending")
                self.put(r["id"], P_RETRY)
                n += 1
        return n

    def redo_rule_items(self, limit: int = 500) -> int:
        """낱말 규칙(흉내)으로만 정리된 자료를 Claude로 다시 정리(낮은 우선순위, 예산 안). 비공개는 안 함."""
        with self.store.conn() as db:
            ids = [r[0] for r in db.execute("""SELECT id FROM item_view WHERE private = 0 AND ai_state = 'done'
                                               AND (model IS NULL OR model LIKE 'rule%') ORDER BY created_at DESC LIMIT ?""", (limit,))]
        now = self.clock.now()
        for iid in ids:
            self.store.set_state(iid, now, ai_state="pending")
            self.put(iid, P_REDO)
        return len(ids)

    def status(self) -> dict:
        with self._cv:
            queued = len(self._best)
        hold = self.why_hold(P_REDO)
        return dict(queued=queued, waiting=len(self.waiting), running=self.running, paused=self.paused,
                    rest_until=self.rest_until if self.clock.now() < self.rest_until else None, hold=hold, done=self.done)
