"""예약 작업(FR-M8, SRS §6.15): 뒤에서 하는 일을 표 하나로 모으고, 잠자기·꺼짐으로 놓친 것은 규칙대로 한 번씩만 따라잡음.

- 정해진 시각 일(아침 브리핑·주간 회고): 가장 최근 예정 시각 하나만 봄(밀린 날 수만큼 되풀이하지 않음).
  늦어도 되는 한도(late)를 넘겼으면 하지 않고 '건너뜀'으로 남김.
- 주기 일(마감 알림·LMS·Claude 버전): 마지막으로 한 뒤 every초가 지났으면. 할 일이 없었으면(None) 기록하지 않음.
- 벽시계가 2분 넘게 건너뛰면 잠자기에서 깨어난 것으로 보고 '깨어남'을 남김(그다음 틱에서 놓친 일을 따라잡음).
- 결과는 schedule_runs(일마다 예정 시각 한 줄, 주기 일은 한 줄을 고쳐 씀)에 남아 ⚙에 '마지막 실행'으로 보임.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime as _dt
from datetime import timedelta as _td
from typing import Callable

log = logging.getLogger("starcompass.scheduler")
WAKE_GAP = 120     # 1분마다 도는데 벽시계가 이보다 더 건너뛰면 잠들었던 것


@dataclass
class Job:
    name: str
    label: str
    run: Callable[[], str | None]              # 한 일을 짧게. None = 할 일이 없었음(기록 안 함)
    at: tuple[int, int] | None = None          # 매일 (시, 분)
    weekday: int | None = None                 # 주 1회면 요일(월=0 … 일=6)
    late: float | None = None                  # 예정 시각 뒤 이 초까지만 따라잡음(None = 언제든 바로)
    every: float | None = None                 # 주기 일: 이 초마다
    again: Callable[[], bool] | None = None    # 이미 했어도 다시 할지(예: 만들다 멈춘 브리핑)
    show: bool | Callable[[], bool] = True     # ⚙ 목록에 보일지

    def last_slot(self, now: _dt) -> _dt | None:
        """지금 이전의 가장 최근 예정 시각."""
        if self.at is None:
            return None
        t = now.replace(hour=self.at[0], minute=self.at[1], second=0, microsecond=0)
        if self.weekday is None:
            return t if t <= now else t - _td(days=1)
        t -= _td(days=(now.weekday() - self.weekday) % 7)
        return t if t <= now else t - _td(days=7)


@dataclass
class Scheduler:
    store: object
    clock: object
    jobs: list[Job]
    last_tick: float | None = None
    on_wake: object = None                         # 깨어나면 부를 것(검색 Claude 새로 띄우기 등)
    checked: dict = field(default_factory=dict)   # 주기 일이 마지막으로 '할 일 없음'을 본 때(DB에 안 씀)

    def tick(self) -> list[str]:
        """1분마다. 한 일의 이름 목록."""
        now = self.clock.now()
        if self.last_tick is not None and now - self.last_tick > WAKE_GAP:
            mins = round((now - self.last_tick) / 60)
            log.info("잠자기·멈춤에서 깨어남(약 %d분) → 놓친 일 따라잡기", mins)
            self.store.record_run("wake", "interval", "ok", now, now, f"약 {_span(mins)} 멈춰 있었음")
            if callable(self.on_wake):
                try:
                    self.on_wake()
                except Exception:
                    log.exception("깨어난 뒤 일 실패")
        self.last_tick = now
        done = []
        for job in self.jobs:
            try:
                if self._one(job, now):
                    done.append(job.name)
            except Exception:
                log.exception("예약 작업 실패: %s", job.name)
        return done

    def _one(self, job: Job, now: float) -> bool:
        if job.every is not None:
            last = self.store.last_run(job.name)
            seen = max(self.checked.get(job.name, 0.0), last["started_at"] if last else 0.0)
            if seen and now - seen < job.every:
                return False
            return self._run(job, "interval", now, record_none=False)
        slot_dt = job.last_slot(_dt.fromtimestamp(now))
        if slot_dt is None:
            return False
        slot = slot_dt.isoformat(timespec="minutes")
        prev = self.store.run_at(job.name, slot)
        if prev and not (prev["status"] in ("ok", "failed") and job.again and job.again()
                         and (job.late is None or now <= slot_dt.timestamp() + job.late)):
            return False
        if job.late is not None and now > slot_dt.timestamp() + job.late:
            self.store.record_run(job.name, slot, "skipped", now, now, "늦어서 건너뜀")
            return False
        return self._run(job, slot, now, record_none=True)

    def _run(self, job: Job, slot: str, now: float, record_none: bool) -> bool:
        try:
            note = job.run()
        except Exception as e:
            log.exception("예약 작업 실패: %s", job.name)
            self.store.record_run(job.name, slot, "failed", now, self.clock.now(), f"{type(e).__name__}: {str(e)[:120]}")
            return True
        if note is None and not record_none:
            self.checked[job.name] = now
            return False
        self.store.record_run(job.name, slot, "ok", now, self.clock.now(), note or "")
        return True

    def note(self, name: str, status: str, note: str) -> None:
        """표 밖에서 도는 일(아이폰 달력 3분마다·바로)도 마지막 실행을 남김."""
        now = self.clock.now()
        self.store.record_run(name, "interval", status, now, now, note)

    def status(self) -> list[dict]:
        """⚙ '뒤에서 하는 일': 보이는 일마다 마지막 실행."""
        last = {r["job"]: r for r in self.store.last_runs()}
        rows = []
        for job in self.jobs:
            if job.show() if callable(job.show) else job.show:
                rows.append(dict(name=job.name, label=job.label, plan=_plan(job), last=last.get(job.name)))
        for name, label in (("phone", "아이폰 달력"), ("wake", "깨어남")):
            if name in last:
                rows.append(dict(name=name, label=label, plan="3분마다" if name == "phone" else "", last=last[name]))
        return rows


WEEK = "월화수목금토일"


def _plan(job: Job) -> str:
    if job.every:
        return f"{int(job.every // 60)}분마다" if job.every < 3600 else f"{int(job.every // 3600)}시간마다" if job.every < 86400 \
            else f"{int(job.every // 86400)}일마다"
    if job.weekday is not None:
        return f"{WEEK[job.weekday]}요일 {job.at[0]}:{job.at[1]:02d}"
    return f"매일 {job.at[0]}:{job.at[1]:02d}"


def _span(mins: int) -> str:
    return f"{mins}분" if mins < 120 else f"{mins // 60}시간" if mins < 48 * 60 else f"{mins // 1440}일"
