"""자동 허용(FR-G7~9, SRS §6.13): 승인할 때 [앞으로 자동 허용]을 고르면 (누가 × 무엇을) 규칙을 만들고,
그 뒤 같은 종류 제안은 승인 대기 없이 바로 반영(actor=automation, ops.auto_rule_id). 위험한 일은 규칙을 만들 수 없음.
자동 처리가 1시간에 20건을 넘으면 멈추고 승인 대기로 돌림 + 알림(한 시간에 한 번).
"""
from __future__ import annotations

import logging
from typing import Callable

log = logging.getLogger("starcompass.autoallow")
DANGEROUS = {"purge", "restore_backup", "move_calendar", "create_token", "delete_item"}
HOURLY_MAX = 20
ACTION_LABEL = {"add_event": "달력에 넣기", "create_subcategory": "새 소분류 만들기", "group_song": "곡 위성 만들기",
                "attach_to_song": "곡 위성에 붙이기"}


class AutoAllow:
    def __init__(self, store, clock, handlers: dict[str, Callable[[int], object]], notifier=None):
        self.store, self.clock, self.handlers, self.notifier = store, clock, handlers, notifier

    def remember(self, pid: int) -> int:
        p = self.store.get_proposal(pid)
        if not p:
            raise ValueError("없는 제안이에요")
        if p["action"] in DANGEROUS:
            raise ValueError("위험한 일은 자동 허용할 수 없어요")
        return self.store.add_auto_rule(p["source"], p["action"], self.clock.now())

    def paused(self) -> bool:
        return self.store.auto_runs_since(self.clock.now() - 3600) >= HOURLY_MAX

    def on_proposal(self, pid: int) -> bool:
        """제안이 막 생김: 켜진 규칙이 있으면 바로 실행. 실행했으면 True."""
        p = self.store.get_proposal(pid)
        if not p or p["status"] != "pending" or p["action"] in DANGEROUS or p["action"] not in self.handlers:
            return False
        rule = self.store.auto_rule(p["source"], p["action"])
        if not rule:
            return False
        if self.paused():
            key = f"auto_pause_note:{int(self.clock.now() // 3600)}"
            if self.notifier and not self.store.get_setting(key):
                self.store.set_setting(key, "1")
                try:
                    self.notifier.notify("스타컴퍼스 · 자동 처리 멈춤", "1시간에 20건이 넘어 확인 탭에서 기다려요", "")
                except Exception:
                    log.exception("알림 실패")
            return False
        label = ACTION_LABEL.get(p["action"], p["action"])
        with self.store.op("automation", "proposal_auto", f"자동 허용: {label}", now=self.clock.now(), proposal_id=pid) as op:
            op["auto_rule_id"] = rule["id"]
            self.handlers[p["action"]](pid)
        self.store.used_auto_rule(rule["id"], self.clock.now())
        return True
