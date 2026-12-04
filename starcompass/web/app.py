"""웹 화면(FastAPI + Jinja2 + HTMX). 127.0.0.1에서만 연다."""
from __future__ import annotations

import html
import json
import logging
import os
import subprocess
import sys
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime as _dt
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from markupsafe import escape
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..about import about_card
from ..adapters.claude_cli import ClaudeCliAnswerer
from ..adapters.clock import SystemClock
from ..adapters.extractors import BasicExtractor
from ..adapters.instagram import InstagramGalleryDl
from ..adapters.mac_calendar import MacCalendar
from ..adapters.mac_notify import MacNotifier
from ..adapters.vision_ocr import VisionOCR
from ..adapters.fetcher import UrllibFetcher
from ..adapters.notion import NotionReader
from ..adapters.rule_enricher import RuleEnricher
from ..domain import DEFAULT_TREE, FAILED, FALLBACK, PENDING, type_code
from ..lms_status import LmsSubmissions
from ..assistant import AUTO_PREP_PER_DAY, BRIEF_HOUR, WEEKLY_AT, Briefing, Chat, DeadlineAlerts, Prep, reset_interrupted, running
from ..inbox import SCAN_EVERY, Inbox, default_dir as default_inbox_dir
from ..phonecal import PhoneCalendar
from ..ports import CalendarError
from ..services import parse_filt, filt_labels, passes, site_of, split_more
from ..services import Ask, Calendar, Deadlines, Graph, Ingest, LmsSync, Search, dday, decide_enter, looks_like_request, parse_view, date_scope
from .mdtext import render_md
from ..ports import RateLimited
from ..scheduler import Job, Scheduler
from ..outbound import GuardedAnswerer, Outbound
from ..smart_search import SmartSearch, Superseded, wants_claude
from ..autoallow import ACTION_LABEL, AutoAllow
from ..subproposals import SubProposals
from ..music import Music, Probe, spotlight_finder
from ..usage import Budget, ClaudeActivity, VersionCheck, make_hold
from ..workqueue import P_NEW, P_REDO, P_RETRY, WorkQueue
from ..store import Store

log = logging.getLogger("starcompass")
HERE = os.path.dirname(os.path.abspath(__file__))
TYPE_LABEL = {"web": "웹 자료", "doc": "문서", "memo": "메모", "photo": "사진", "song": "곡 카드"}
GRAPH_DEFAULTS = {"shape": "solar", "look": "rich", "quality": "normal"}
TEXT_SIZES = ("m", "l", "xl")   # 글씨: 보통 · 크게(처음 값) · 아주 크게
# 이 이름으로 들어온 요청만 받음(DNS 리바인딩 막기). 폰에서 tailscale serve 등으로 열면 STARCOMPASS_ALLOWED_HOSTS에 그 이름을 더함
DEFAULT_HOSTS = ("127.0.0.1", "localhost")
# 브라우저가 스크립트를 돌릴 수 있는 종류: 원본을 보여 줄 때 sandbox로 가둠(스타컴퍼스 권한으로 못 돌게)
ACTIVE_TYPES = ("text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml", "text/javascript",
                "application/javascript")


# 폰(맥 밖, tailscale 이름으로 들어온 요청): 화면만 폰 폭으로(지도 탭 없음). 할 수 있는 일은 맥과 같음
# (사용자 결정 12/02 — Tailscale 사설망이라 내 기기만 들어옴. PRD D15 갱신).
def is_phone(host: str | None) -> bool:
    return (host or "").split(":")[0] not in DEFAULT_HOSTS


def same_mac(request) -> bool:
    """이 맥의 브라우저에서 들어왔나(127.0.0.1·localhost). 폰(Tailscale 주소)에선 '로직에서 열기'·'Finder' 버튼을 숨김."""
    return not is_phone(request.headers.get("host"))


def allowed_hosts() -> list[str]:
    extra = [h.strip() for h in os.environ.get("STARCOMPASS_ALLOWED_HOSTS", "").split(",") if h.strip()]
    return [*DEFAULT_HOSTS, *extra]


def file_headers(mime: str | None) -> dict:
    """원본·표지 응답 헤더. 모든 파일: 종류 추측 금지. 스크립트가 돌 수 있는 종류: sandbox(스크립트·같은 출처 권한 없음)."""
    h = {"X-Content-Type-Options": "nosniff"}
    m = (mime or "").split(";")[0].strip().lower()
    if m in ACTIVE_TYPES or m.endswith("+xml") or "javascript" in m:
        h["Content-Security-Policy"] = "sandbox"
    return h


def make_enricher(store: Store, clock, data_dir: str):
    """실제 정리기: 구독 Claude(haiku). claude가 없거나 설정 ai_enrich=rule이면 낱말 규칙."""
    from ..adapters.claude_cli import ClaudeJsonRunner
    from ..adapters.claude_enricher import ClaudeEnricher
    from ..enrich_spec import Spec
    from ..outbound import GuardedRunner, Outbound
    from ..service import find_claude
    if store.get_setting("ai_enrich", "claude") == "rule" or not find_claude():
        return RuleEnricher()

    def on_call(c: dict) -> None:
        store.record_ai_call(clock.now(), c["task"], c.get("model"), "bg", c.get("sec"), c.get("usage"), c.get("cost"))
    today = lambda: _dt.fromtimestamp(clock.now()).strftime("%Y-%m-%d (%a)")   # noqa: E731
    runner = GuardedRunner(ClaudeJsonRunner(os.path.join(data_dir, "ai")), Outbound(store))   # 비밀값 가리기·비공개 검사
    return ClaudeEnricher(runner, lambda: Spec(store.pairs(), store.top_tags(), store.hints()),
                          model=store.get_setting("ai_model_enrich", "haiku"), today=today, on_call=on_call)


# ⚙ 작업별 Claude 모델(FR-M5): 값 ''은 Claude Code 기본 설정을 따름
MODEL_CHOICES = {"enrich": ("haiku", "sonnet"), "search": ("haiku", "sonnet"), "answer": ("", "haiku", "sonnet", "opus")}
MODEL_DEFAULT = {"enrich": "haiku", "search": "haiku", "answer": ""}
MODEL_NAME = {"": "기본", "haiku": "Haiku", "sonnet": "Sonnet", "opus": "Opus"}
MODEL_ROWS = [(k, label, [(v, MODEL_NAME[v]) for v in MODEL_CHOICES[k]])
              for k, label in (("enrich", "정리"), ("search", "검색"), ("answer", "답"))]


def create_app(data_dir: str, fetcher=None, enricher=None, clock=None, background: bool = True, answerer=None,
               inbox_dir: str | None = None, notifier=None, device_calendar=None, secrets=None, quiet: bool = False,
               lms_submissions=None) -> FastAPI:
    """quiet=True: 시험 서버(데이터 복사본)용. 정리 큐·Claude는 돌고, 맥 밖으로 닿는 일(받은 폴더·아이폰 달력·LMS·알림·예약)은 끔."""
    os.makedirs(data_dir, exist_ok=True)
    store = Store(os.path.join(data_dir, "starcompass.db"))
    clock = clock or SystemClock()
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="정리") if background else None
    ocr = VisionOCR(os.path.join(data_dir, "bin")) if background else None   # 시험(background=False)에선 끔
    if enricher is None:
        enricher = make_enricher(store, clock, data_dir) if background else RuleEnricher()
    extractor = BasicExtractor(ocr)
    if background:   # 파일 글 꺼내기는 따로 떨어진 프로세스에서(시간 제한·메모리 상한, 이상한 파일 10종 시험)
        from ..adapters.isolated import IsolatedExtractor
        extractor = IsolatedExtractor(extractor, os.path.join(data_dir, "bin"))
    ingest = Ingest(store, fetcher or UrllibFetcher(), extractor, enricher, clock, os.path.join(data_dir, "files"),
                    fallback=None if isinstance(enricher, RuleEnricher) else RuleEnricher())
    if hasattr(ingest.fetcher, "post_json"):   # 노션 공개 페이지는 화면용 데이터 주소로 본문을 받음
        ingest.notion = NotionReader(ingest.fetcher.post_json)
    gdl = os.path.join(os.path.dirname(sys.executable), "gallery-dl")
    if background and os.path.exists(gdl):   # 인스타 게시물 읽기(맥 크롬 로그인 쿠키, 시험에선 끔)
        ingest.social = InstagramGalleryDl(gdl)

    def mark_failed(iid: int, e: Exception) -> None:
        it = store.get(iid) or {}
        states = {k: FAILED for k in ("extract_state", "ai_state", "index_state") if it.get(k) == PENDING}
        store.set_state(iid, clock.now(), error=f"정리하다 멈춤: {type(e).__name__}", **states)

    def safe_process(iid: int) -> None:
        try:
            ingest.process(iid)
        except RateLimited:
            pass                 # 시험(바로 처리): 한도면 AI는 pending으로 남음
        except Exception as e:  # 한 자료가 실패해도 다른 자료는 계속
            log.exception("정리 실패 %s", iid)
            mark_failed(iid, e)

    subs = SubProposals(store, clock)        # 새 소분류 제안(FR-K4)
    ingest.on_enriched = subs.note
    # 정리 작업 큐(FR-P6): 방금 저장한 것 먼저, 한도면 쉬고, 멈춤·재개. 시험(background=False)에선 바로 처리
    queue = WorkQueue(store, clock, ingest.process, on_fail=mark_failed)
    # Claude 아껴 쓰기(AI-15~17): 예산·내 Claude Code 쓰는 중이면 양보·버전 바뀌면 확인 호출
    claude_on = not isinstance(ingest.enricher, RuleEnricher) and hasattr(ingest.enricher, "runner")
    budget = Budget(store, clock)
    from ..service import claude_version
    vcheck = VersionCheck(store, claude_version, lambda: ingest.enricher.enrich("호출 확인", "스타컴퍼스 정리 호출이 되는지 보는 짧은 메모.", "종류: 메모"))
    if claude_on:
        queue.hold = make_hold(budget, ClaudeActivity() if background else None, vcheck.problem)

    for e in (ingest.enricher, ingest.fallback):   # 낱말 규칙(흉내·대신할 길): 지금 분류에 맞춘 규칙
        if hasattr(e, "sync_rules"):
            e.sync_rules([(c["name"], sb["name"]) for c in store.tree() for sb in c["subs"]], store.user_subs())
    ingest.run = (lambda fn, iid: queue.put(iid, P_NEW)) if pool else (lambda fn, iid: safe_process(iid))
    search = Search(store)
    lane = None
    if background and not isinstance(enricher, RuleEnricher):   # 검색 줄: 미리 띄운 Claude(AI-12), 시험 서버에서도
        from ..adapters.claude_lane import ClaudeLane
        lane = ClaudeLane(os.path.join(data_dir, "search"), model=store.get_setting("ai_model_search", "haiku"),
                          on_call=lambda c: store.record_ai_call(clock.now(), "search", lane.model, "search", c.get("sec"), c.get("usage"),
                                                                 c.get("cost"), c.get("ok", True)))
    smart = SmartSearch(store, search, lane, clock, Outbound(store))
    graph = Graph(store, clock)
    cal = Calendar(store, clock)
    deadlines = Deadlines(store, clock)
    if secrets is None and background and not quiet and sys.platform == "darwin":   # 비밀값은 맥 키체인에(시험에선 DB)
        try:
            from ..adapters.keychain import KeychainSecrets
            secrets = KeychainSecrets()
        except Exception:
            log.warning("키체인을 쓸 수 없어 비밀값을 DB에 둠", exc_info=True)
    lms = LmsSync(store, ingest.fetcher, clock, secrets)
    lmsw = lms_submissions or LmsSubmissions(store, clock, lms.secrets, lms_url=lms.url)   # 제출 확인(무들 앱 통로)
    from ..adapters.keychain import SettingsSecrets
    bk_secrets = secrets or SettingsSecrets(store, "secret:")      # 백업 암호(키체인, 시험에선 DB)
    offsite_dir = os.environ.get("STARCOMPASS_OFFSITE_DIR") or (None if background and not quiet else os.path.join(data_dir, "offsite-test"))
    if lms.migrate_from_db():
        log.info("LMS 달력 주소(토큰)를 DB에서 키체인으로 옮김")
    ingest.after = deadlines.scan   # 정리가 끝나면 기한·약속 찾기 → 확인 탭 제안

    def enriched(iid, en):
        subs.note(iid, en)
        deadlines.from_claude(iid, en)  # 문서 파일은 규칙 대신 Claude가 찾은 날짜로
    ingest.on_enriched = enriched
    # 밖으로 나가는 글은 한 곳에서: 비밀값 가리기 + 비공개 자료 두 번째 겹(AI-18, FR-G13)
    answer_inner = answerer or ClaudeCliAnswerer(os.path.join(data_dir, "ask"), model=store.get_setting("ai_model_answer", "") or None)
    ask = Ask(store, search, GuardedAnswerer(answer_inner, Outbound(store),
                                             on_call=lambda c: store.record_ai_call(clock.now(), "answer", getattr(answer_inner, "model", None),
                                                                                    "ask", c.get("sec"), ok=c.get("ok", True))),
              clock)
    ask.smart = smart
    ask_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="답변") if background else None
    ask_submit = (lambda fn, jid: ask_pool.submit(fn, jid)) if ask_pool else (lambda fn, jid: fn(jid))
    # 비서: 마감 알림(맥 알림 센터) · 아침 브리핑 · 주간 회고 · 마감 준비 · 비서 창
    bg = (lambda fn, *a: ask_pool.submit(fn, *a)) if ask_pool else (lambda fn, *a: fn(*a))
    notifier = notifier or (MacNotifier() if background and not quiet else None)
    alerts = DeadlineAlerts(store, clock, notifier) if notifier else None
    brief = Briefing(store, clock, ask.answerer, notifier)
    prep = Prep(store, clock, ask)
    chat = Chat(store, clock, ask)

    def job_alerts() -> str | None:
        """마감 알림, D-3 마감은 준비 계획(하루 3개까지)."""
        if not alerts:
            return None
        fired = alerts.tick()
        today = _dt.fromtimestamp(clock.now()).date().isoformat()
        for e in fired:
            auto_key = f"prep_auto:{today}"
            n = int(store.get_setting(auto_key, "0"))
            if e["stage"] == "d3" and n < AUTO_PREP_PER_DAY and not prep.get(e["id"]):   # 끊긴 건 켤 때 지워짐
                prep.start(e["id"], bg)
                store.set_setting(auto_key, str(n + 1))
        return f"알림 {len(fired)}개 보냄" if fired else None

    def job_brief(kind: str):
        def run() -> str:
            if not brief.needs(kind):
                return "이미 만들어 둠"
            brief.start(kind, bg, notify=True)
            return "만듦"
        return run

    def job_lms() -> str | None:
        if not lms.status()["due"]:
            return None
        return lms.sync()["note"]

    def job_lms_done() -> str | None:
        """3시간마다: 제출·응시·이수가 확인된 LMS 마감을 끝냄으로."""
        if not lmsw.status()["due"]:
            return None
        r = lmsw.check()
        if r.get("done"):
            phone_kick()
        return r["note"]

    def job_claude() -> str:
        """Claude Code 버전: 켤 때와 하루 한 번(실패면 1시간마다). 바뀌었으면 짧은 정리 호출로 확인하고, 통과해야 정리를 이어 함(AI-17)."""
        v, old = claude_version(), store.get_setting("claude_version")
        if v and v != old:
            store.set_setting("claude_version", v)
            if old:
                log.info("Claude Code 버전이 바뀜: %s → %s", old, v)
        if not claude_on:
            return v or "찾지 못함"
        note = vcheck.run()
        if not vcheck.problem():
            queue.release()
        return note

    # 예약 작업 표(SRS §6.15): 놓친 건 한 번씩만, 늦으면 건너뜀
    jobs = [
        Job("alerts", "마감 알림", job_alerts, every=60, show=bool(alerts)),
        Job("brief_morning", "아침 브리핑", job_brief("morning"), at=(BRIEF_HOUR, 0), late=4 * 3600,
            again=lambda: brief.needs("morning")),
        Job("brief_weekly", "주간 회고", job_brief("weekly"), at=(WEEKLY_AT[1], 0), weekday=WEEKLY_AT[0], late=16 * 3600,
            again=lambda: brief.needs("weekly")),
        Job("lms", "LMS 가져오기", job_lms, every=1800, show=lambda: bool(lms.url())),
        Job("lms_done", "LMS 제출 확인", job_lms_done, every=1800, show=lambda: bool(lmsw.token())),
        Job("ai_retry", "정리 다시 해 보기", lambda: (f"{n}개 다시" if (n := queue.retry_failed()) else None), every=600, show=False),
    ]
    from ..backup import FailWatch
    bk_watch = FailWatch(store, notifier)

    def job_backup() -> str:
        """백업 하나 + 실패 세기(서로 다른 날 3번 연달아 실패하면 맥 알림, FR-M3)."""
        try:
            note = _backup_once()
        except Exception as e:
            bk_watch.failed(clock.now(), f"{type(e).__name__}: {e}")
            raise
        bk_watch.ok()
        return note

    def _backup_once() -> str:
        """매일 3:00(놓치면 바로): 맥 안 백업 + (암호를 적어 둔 뒤면) 암호 건 바깥 사본."""
        from ..backup import local_backup, offsite_backup, password
        r = local_backup(data_dir, clock.now())
        note = f"맥 안 · 자료 {r['items']}개"
        if store.get_setting("backup_offsite") == "1" and not quiet:
            pw, _ = password(bk_secrets, create=False)
            if pw:
                o = offsite_backup(r["path"], pw, offsite_dir)
                note += f" · iCloud 사본 {o['size'] // 1024}KB"
                store.set_setting("backup_offsite_at", str(clock.now()))
        store.set_setting("backup_at", str(clock.now()))
        return note
    jobs.append(Job("backup", "백업", job_backup, at=(3, 0), late=None))
    jobs.append(Job("cleanup", "정해진 청소(휴지통 30일)", lambda: (f"{n}개 영구 삭제" if (n := ingest.purge_trash()) else "지울 것 없음"),
                    at=(3, 30), late=None))
    if background:
        jobs.append(Job("claude", "Claude Code 버전", job_claude, every=86400))
        if claude_on:   # 흉내로만 정리된 예전 자료를 천천히 Claude로(D13)
            jobs.append(Job("redo_rule", "예전 자료 다시 정리", lambda: (f"{n}개 넣음" if (n := queue.redo_rule_items()) else None),
                            every=3600, show=False))
        jobs.append(Job("claude_recheck", "Claude 확인 다시", lambda: job_claude() if vcheck.problem() else None, every=3600, show=False))
    # 음악 작업 폴더·곡 카드(v0.2, SRS §6.10): 로직·음원은 복사하지 않고 연결. 시험에선 Spotlight·iCloud 받기·Claude 끔
    outside = background and not quiet
    from ..inbox import icloud_download
    music = Music(store, clock, ingest.files_dir, probe=Probe(ocr=ocr), finder=spotlight_finder if outside else None,
                  downloader=icloud_download if outside else None, runner=ingest.enricher.runner if claude_on and outside else None,
                  on_call=lambda c: store.record_ai_call(clock.now(), c.get("task", "group_files"), c.get("model"), "bg", c.get("sec"),
                                                         c.get("usage"), c.get("cost")))
    ingest.on_linked = music.refresh
    jobs.append(Job("music", "음악 작업 폴더", music.scan_all, every=300,   # 12/04 사용자: 1분→5분(급하면 음악 칸 '지금' 단추)
                     show=lambda: bool(music.folders())))
    # 자동 허용(FR-G7~9): 제안이 생길 때 켜진 규칙이 있으면 바로(1시간 20건 넘으면 멈춤)
    autoallow = AutoAllow(store, clock, {"add_event": lambda pid: (deadlines.approve(pid), phone_kick()),
                                         "create_subcategory": lambda pid: (subs.approve(pid), sync_rules()),
                                         "group_song": music.approve, "attach_to_song": music.approve}, notifier)
    store.on_proposal = autoallow.on_proposal
    sched = Scheduler(store, clock, jobs)
    app_tick = sched.tick

    # 아이폰 달력(맥 캘린더 = iCloud) — 시험에선 가짜를 줌, 앱에선 '스타컴퍼스 달력' 도우미
    device = device_calendar or (MacCalendar(os.path.join(data_dir, "bin")) if background and not quiet and sys.platform == "darwin" else None)
    phone = PhoneCalendar(store, clock, device) if device else None
    phone_wake = threading.Event()

    def phone_kick() -> None:
        """스타컴퍼스에서 일정이 바뀌면 곧바로 아이폰에도(1분마다 기다리지 않고)."""
        if phone and phone.on():
            phone_wake.set()
    deadlines.on_added = phone_kick         # 메모 속 기한을 바로 넣었을 때도 아이폰에

    # 받은 폴더(아이폰 단축어·Finder) — 시험에선 inbox_dir를 직접 줌, 앱에선 iCloud Drive/스타컴퍼스/받은 폴더
    in_dir = inbox_dir or os.environ.get("STARCOMPASS_INBOX") or (default_inbox_dir() if background and not quiet else None)
    inbox = Inbox(in_dir, ingest, clock) if in_dir else None


    @asynccontextmanager
    async def lifespan(_app):
        if pool:   # 켤 때 덜 끝난 자료 이어서 정리(방금 저장한 것보다 뒤로)
            ids = store.unfinished()
            for iid in ids:
                it = store.get(iid) or {}
                # 이미 정리 결과(흉내 포함)가 있는 자료의 '다시 정리'는 원래대로 낮은 우선순위(예산·양보를 지킴)
                queue.put(iid, P_REDO if it.get("model") and it.get("extract_state") != "pending" else P_RETRY)
        else:
            ids = [None] * ingest.resume()
        if ids:
            log.info("덜 끝난 자료 %d개 이어서 정리", len(ids))
        n = reset_interrupted(store)   # 지난번 꺼질 때 만들다 끊긴 브리핑·준비 계획은 다시 만들게
        if n:
            log.info("만들다 끊긴 브리핑·준비 계획 %d개를 다시 만들게 함", n)
        stop = threading.Event()
        if pool:
            pool.submit(deadlines.backfill)          # 이미 넣어 둔 자료도 한 번 훑기
            threading.Thread(target=queue.run_forever, args=(stop,), daemon=True, name="정리").start()
            if lane:
                threading.Thread(target=lane.prewarm, daemon=True, name="검색 Claude 미리").start()

            def schedule_loop():                      # 예약 작업: 켠 뒤 10초, 그다음 1분마다(잠자기 뒤엔 따라잡기)
                if stop.wait(10):
                    return
                while True:
                    try:
                        sched.tick()
                    except Exception:
                        log.exception("예약 작업 실패")
                    if stop.wait(60):
                        return
            if not quiet:
                threading.Thread(target=schedule_loop, daemon=True, name="예약").start()

            if phone:
                def phone_loop():                     # 아이폰 달력: 3분마다, 스타컴퍼스에서 바꾸면 바로
                    first = True
                    while True:
                        if not first and phone_wake.wait(180) and stop.is_set():
                            return
                        if stop.is_set():
                            return
                        first = False
                        phone_wake.clear()
                        if phone.on():
                            try:
                                phone.sync()
                                sched.note("phone", "ok", phone.state().get("note") or "")
                            except CalendarError as e:
                                phone._set("note", f"실패: {e}")
                                sched.note("phone", "failed", str(e)[:120])
                            except Exception:
                                log.exception("아이폰 달력 맞추기 실패")
                threading.Thread(target=phone_loop, daemon=True, name="아이폰 달력").start()

            if inbox:
                inbox.ensure()

                def watch():                          # 1.5초마다 받은 폴더 훑기
                    while not stop.wait(SCAN_EVERY):
                        try:
                            if inbox.scan():
                                log.info("받은 폴더에서 %d개 넣음", inbox.last["n"])
                        except Exception:
                            log.exception("받은 폴더 훑기 실패")
                threading.Thread(target=watch, daemon=True, name="받은 폴더").start()
        yield
        stop.set()
        queue.wake()
        phone_wake.set()
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="스타컴퍼스 프로토타입", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.store, app.state.ingest, app.state.inbox, app.state.music = store, ingest, inbox, music
    app.state.tick = app_tick
    app.state.sched = sched
    app.state.queue = queue
    app.state.autoallow = autoallow
    app.state.smart = smart
    if lane:
        sched.on_wake = lane.reset          # 잠자기 뒤 미리 띄운 검색 Claude는 버리고 새로(SP-7)
    app.state.phone = phone
    app.state.ask, app.state.brief = ask, brief
    app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
    tpl = Jinja2Templates(directory=os.path.join(HERE, "templates"))
    static_dir = os.path.join(HERE, "static")
    tpl.env.globals["asset_v"] = str(int(max(os.path.getmtime(os.path.join(r, f))   # 고치면 주소가 바뀌어 브라우저가 새로 받음
                                             for r, _, fs in os.walk(static_dir) for f in fs)))
    tpl.env.globals.update(TYPE_LABEL=TYPE_LABEL, type_code=type_code)
    tpl.env.filters["mdtext"] = render_md
    tpl.env.filters["split_more"] = split_more
    tpl.env.filters["date"] = lambda ts: time.strftime("%Y.%m.%d", time.localtime(ts)) if ts else ""
    tpl.env.filters["md"] = lambda ts: time.strftime("%m.%d", time.localtime(ts)).lstrip("0") if ts else ""
    tpl.env.filters["hm"] = lambda ts: time.strftime("%H:%M", time.localtime(ts)) if ts else ""
    tpl.env.filters["datetime"] = lambda ts: time.strftime("%Y.%m.%d %H:%M", time.localtime(ts)) if ts else ""
    tpl.env.filters["size"] = lambda n: "" if not n else f"{n / 1024:.0f}KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f}MB"

    @app.get("/manifest.webmanifest")
    def manifest():
        """홈 화면에 추가(아이폰·안드로이드): 앱처럼 꽉 찬 화면."""
        return JSONResponse({
            "name": "스타컴퍼스", "short_name": "스타컴퍼스", "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": "#03060D", "theme_color": "#03060D", "lang": "ko",
            "icons": [{"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
        }, media_type="application/manifest+json")

    @app.middleware("http")
    async def same_origin_only(request: Request, call_next):
        # 다른 사이트가 내 브라우저로 이 주소에 몰래 POST 하지 못하게
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return JSONResponse({"error": "다른 곳에서 온 요청은 받지 않아요"}, status_code=403)
        return await call_next(request)

    # 맨 바깥(가장 먼저 검사): 정해 둔 이름(127.0.0.1·localhost)으로 들어온 요청만. 나쁜 사이트가 제 도메인을
    # 127.0.0.1로 바꿔 치는 DNS 리바인딩이면 Host가 그 도메인이라 여기서 막힘(위 Origin 검사만으로는 통과됨)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())

    # 12/03 사용자: '확인 탭은 딱 확인해야 할 것만, D-day는 일정 탭으로' → 마감(D-day)은 일정 탭, 확인 탭엔 승인할 제안만
    def proposal_rows():
        """확인 탭: 자료에서 찾은 날짜 제안(달력에 넣을까요?), 가까운 순."""
        now = clock.now()
        rows = []
        for p in store.proposals():
            if p["action"] != "add_event":
                continue
            pl = p["payload"]
            hh, mm = (int(x) for x in (pl.get("start") or "00:00").split(":"))
            from datetime import date as _d, datetime as _dtt
            d = _d.fromisoformat(pl["day"])
            due = _dtt(d.year, d.month, d.day, hh, mm).timestamp()
            rows.append(dict(kind="proposal", id=p["id"], title=pl["title"], due=due, item_id=p["item_id"],
                             from_title=pl.get("item_title") or "", ev_kind=pl.get("kind", "event"), **dday(due, now)))
        rows.sort(key=lambda r: r["due"])
        return rows

    def due_list():
        """일정 탭: 달력의 마감(LMS·아이폰·승인한 것), 가까운 순. D-day와 색 단계. 사흘 지난 것까지."""
        now = clock.now()
        rows = [dict(kind="deadline", id=e["id"], title=e["title"], due=e["start_at"], item_id=e["item_id"],
                     src={"lms": "LMS", "icloud": "아이폰"}.get(e["provider"], ""), **dday(e["start_at"], now))
                for e in store.deadlines(now - 3 * 86400, now + 60 * 86400)]
        rows.sort(key=lambda r: r["due"])
        return rows

    def check_count() -> int:
        """확인 탭 숫자: 사용자가 정해야 하는 것만(분류 확인·날짜 제안·새 소분류·곡 카드·LMS→아이폰)."""
        waiting = 1 if phone and phone.lms_waiting() else 0      # 'LMS 마감을 아이폰에 넣을까요' 카드
        return store.counts()["review"] + waiting + len(subs.pending()) + len(music.pending()) + len(proposal_rows())

    def due_count() -> int:
        """일정 탭 숫자: 사흘 안(지난 것 포함)에 끝내야 하는 마감."""
        return sum(1 for r in due_list() if r["days"] <= 3)

    def ctx(request: Request, **kw):
        tree = store.tree()
        cat_idx = {c["id"]: c["color"] % 12 for c in tree}   # 지도와 같은 카테고리 색(분류마다 정해진 색 번호)
        return dict(request=request, tree=tree, counts=store.counts(), cat_idx=cat_idx, phone_mode=is_phone(request.headers.get("host")), **kw)

    # ---------- 화면: 한 페이지 + 탭(검색·넣기·지도·달력·일정·확인) ----------
    def prefs():
        return {k: store.get_setting("graph_" + k, v) for k, v in GRAPH_DEFAULTS.items()}

    def inbox_status() -> dict | None:
        if not inbox:
            return None
        home = os.path.expanduser("~/Library/Mobile Documents/com~apple~CloudDocs")
        shown = inbox.folder.replace(home, "iCloud Drive").replace(os.path.expanduser("~"), "~").replace(os.sep, " › ")
        return dict(path=shown.strip(" ›"), **inbox.last)

    @app.post("/api/inbox/open")
    def inbox_open():
        """받은 폴더를 Finder로 엶(맥에서 도는 프로토타입 전용)."""
        if not inbox:
            raise HTTPException(404, "받은 폴더가 없어요")
        inbox.ensure()
        subprocess.run(["open", inbox.folder], check=False, timeout=10)
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def shell(request: Request):
        st = lms.status()
        return tpl.TemplateResponse(request, "index.html", ctx(request, prefs=prefs(), check_n=check_count(), due_n=due_count(), lms=st, lw=lmsw.status(), inbox=inbox_status(),
                                                                text_size=store.get_setting("ui_text", "l"), jobs=job_rows(),
                                                                phone=phone.state() if phone else None))

    def job_rows() -> list[dict]:
        rows, now = [], clock.now()
        if claude_on:   # 맨 위: Claude 정리 상태와 남은 예산
            st = queue.status()
            state = st["hold"] or ("정리 중" if st["running"] else f"대기 {st['queued']}개" if st["queued"] else "할 일 없음")
            if st["waiting"]:
                state += f" · 미룬 것 {st['waiting']}개"
            rows.append(dict(name="ai", label="Claude 정리", plan=f"5시간에 {budget.left()}/{budget.limit()}번 남음", when=state,
                             state="failed" if vcheck.problem() else "", note=vcheck.problem() or ""))
        for r in sched.status():
            last = r["last"]
            r["when"] = ago(last["started_at"], now) if last else "아직 안 함"
            r["state"] = last["status"] if last else ""
            r["note"] = (last or {}).get("note") or ""
            rows.append(r)
        return rows

    def ago(ts: float, now: float) -> str:
        d = now - ts
        if d < 90:
            return "방금"
        if d < 3600:
            return f"{int(d // 60)}분 전"
        if _dt.fromtimestamp(ts).date() == _dt.fromtimestamp(now).date():
            return "오늘 " + time.strftime("%H:%M", time.localtime(ts))
        return time.strftime("%m.%d %H:%M", time.localtime(ts)).lstrip("0")

    @app.get("/api/queue")
    def queue_status():
        return queue.status()

    @app.post("/api/queue/pause")
    def queue_pause(on: int = Form(1)):
        """Claude 정리 일시정지·재개(FR-M2). 멈춰도 저장·글 꺼내기·단어 검색은 됨."""
        queue.pause(bool(on))
        return queue.status()

    @app.get("/f/usage", response_class=HTMLResponse)
    def usage_fragment(request: Request):
        """⚙ Claude 사용량(FR-M1·P17): 오늘 호출 수(정리·검색·답), 5시간 예산, 대기·쉬는 중, 멈추기(FR-M2)."""
        d = _dt.fromtimestamp(clock.now())
        today = _dt(d.year, d.month, d.day).timestamp()
        by = store.ai_calls_by_lane(today)
        st = queue.status()
        cur = {k: store.get_setting(f"ai_model_{k}", MODEL_DEFAULT[k]) for k in MODEL_CHOICES}
        return tpl.TemplateResponse(request, "_usage.html", ctx(request, by=by, total=sum(by.values()), st=st, claude=claude_on,
                                                                models=MODEL_ROWS, cur=cur,
                                                                left=budget.left(), limit=budget.limit(),
                                                                rest=ago(st["rest_until"], clock.now()).replace(" 전", "") if st["rest_until"] else ""))

    @app.post("/api/settings/model", response_class=HTMLResponse)
    def set_model(request: Request, task: str = Form(...), model: str = Form("")):
        """⚙ 작업별 Claude 모델(FR-M5). 다시 켜지 않아도 다음 호출부터: 정리기·답하기는 값만, 검색 줄은 새로 띄움."""
        if model not in MODEL_CHOICES.get(task, ()):
            raise HTTPException(400, "고를 수 없는 모델이에요")
        store.set_setting(f"ai_model_{task}", model)
        if task == "enrich" and hasattr(ingest.enricher, "model"):
            ingest.enricher.model = model
        elif task == "search" and lane is not None:
            lane.model = model
            lane.reset()
        elif task == "answer" and hasattr(answer_inner, "model"):
            answer_inner.model = model or None
        log.info("Claude 모델 바꿈: %s → %s", task, model or "기본")
        return usage_fragment(request)

    @app.post("/api/queue/toggle", response_class=HTMLResponse)
    def queue_toggle(request: Request):
        queue.pause(not queue.paused)
        return usage_fragment(request)

    @app.get("/f/jobs", response_class=HTMLResponse)
    def jobs_fragment(request: Request):
        """⚙ '뒤에서 하는 일': 예약 작업마다 마지막 실행."""
        return tpl.TemplateResponse(request, "_jobs.html", ctx(request, jobs=job_rows()))

    def scope_title(view: str) -> str:
        sc = parse_view(view)
        if not sc:
            return ""
        if sc[0] == "sub_id":
            return " › ".join(store.sub_path(sc[1]))
        return next((c["name"] for c in store.tree() if c["id"] == sc[1]), "")

    @app.get("/f/search/smart", response_class=HTMLResponse)
    def smart_fragment(request: Request, q: str = "", view: str = "", since: str = "", fmt: str = "", memo: str = "", site: str = ""):
        """Enter를 누른 문장 질문: Claude가 풀고 고른 결과로 바꿔 끼울 조각. 짧은 단어 검색·버려진 검색은 빈 응답(204)."""
        if not wants_claude(q) or smart.lane is None:
            return HTMLResponse("", status_code=204)
        title = scope_title(view)
        try:
            res = smart.run(q, view=view if title else "", filt=parse_filt(since, fmt, memo, site))
        except Superseded:
            return HTMLResponse("", status_code=204)
        return tpl.TemplateResponse(request, "_results.html", ctx(request, res=res, q=q, scope=title, when=None, smart=True,
                                                                 flabels=filt_labels(parse_filt(since, fmt, memo, site))))

    @app.get("/f/sites", response_class=HTMLResponse)
    def sites_fragment(request: Request):
        """거르기 창의 '출처': 링크가 많은 사이트 8곳(FR-S6). 링크가 없으면 빈 조각(칸이 숨음)."""
        from collections import Counter
        top = Counter(h for h in map(site_of, store.source_urls()) if h).most_common(8)
        return tpl.TemplateResponse(request, "_sites.html", ctx(request, sites=top))

    @app.get("/f/search", response_class=HTMLResponse)
    def search_fragment(request: Request, q: str = "", view: str = "", since: str = "", fmt: str = "", memo: str = "", site: str = ""):
        title = scope_title(view)
        filt = parse_filt(since, fmt, memo, site)
        if filt and not q.strip():   # 거르기만: 최근 자료 중 조건에 맞는 것
            items = [it for it in store.list(limit=400, light=True) if passes(it, filt, time.time())][:60]
            res = dict(results=[dict(item=it, snippet=[], loc=None, loc_i=None) for it in items], terms=[])
            return tpl.TemplateResponse(request, "_results.html", ctx(request, res=res, q="", scope=title, when=None, flabels=filt_labels(filt)))
        if q.strip():   # 대분류·소분류를 열어 둔 채 찾으면 그 안에서만
            ds = date_scope(q, clock.now())   # '이번 주 과제' → 그 기간 일정을 맨 위에(Claude 없이 바로)
            when = dict(ds, events=cal.in_scope(ds)) if ds else None
            return tpl.TemplateResponse(request, "_results.html", ctx(request, res=search.run(q, view=view if title else "", filt=filt), q=q,
                                                                     scope=title, when=when, flabels=filt_labels(filt)))
        if title:
            key, num = parse_view(view)
            return tpl.TemplateResponse(request, "_browse.html", ctx(request, items=store.list(limit=200, light=True, **{key: num}), title=title, view=view))
        # 첫 화면: 대분류 + '최근 넣은 것'(넣기 탭에서 옮김, 12/03 사용자 요청 · 해시태그 모음은 뺌)
        return tpl.TemplateResponse(request, "_browse.html", ctx(request, items=store.list(limit=8, light=True), title=None))

    @app.post("/api/ask")
    def ask_start(q: str = Form(...), force: int = Form(0), view: str = Form("")):
        """찾기 칸의 부탁 → 구독 Claude가 내 자료를 근거로 답함(읽기만, 아무것도 바꾸지 않음). view가 있으면 그 분류 자료만."""
        q = q.strip()[:500]
        if not q or (not force and not looks_like_request(q)):
            return {"id": None}
        return {"id": ask.start(q, ask_submit, view=view if scope_title(view) else "")}

    def todo_section(text: str) -> str:
        m = re.search(r"^#+\s*할\s*일.*?$(.*?)(?=^#+\s|\Z)", text or "", re.M | re.S)
        return m.group(1) if m else ""

    @app.get("/f/answer/{jid}", response_class=HTMLResponse)
    def ask_fragment(request: Request, jid: str):
        job = ask.jobs.get(jid)
        if not job:
            return HTMLResponse("")
        if job["mode"] == "item" and job["status"] == "done" and "todos_done" not in job:
            it = store.get(job["iid"])
            job["todos"] = deadlines.candidates(it, todo_section(job["text"]), explicit_only=False) if it else []   # 방금 Claude가 쓴 할 일이라 '오늘'도 믿음
            job["todos_done"] = True
        return tpl.TemplateResponse(request, "_answer.html", ctx(request, job=job))

    @app.post("/items/{iid}/ask", response_class=HTMLResponse)
    def ask_item(request: Request, iid: int, q: str = Form("")):
        """자료 하나: 질문이 없으면 Claude 정리. 보여 주기만 하고, 저장은 [메모에 넣기]를 눌러야."""
        it = store.get(iid)
        if not it:
            raise HTTPException(404)
        try:
            jid = ask.start_item(it, q.strip()[:500], ask_submit)
        except ValueError as e:
            return HTMLResponse(f'<p class="ans-err">{escape(str(e))}</p>')
        return tpl.TemplateResponse(request, "_answer.html", ctx(request, job=ask.jobs[jid]))

    @app.post("/items/{iid}/note/append", response_class=HTMLResponse)
    def note_append(request: Request, iid: int, jid: str = Form(...)):
        job = ask.jobs.get(jid)
        it = store.get(iid)
        if not job or not it or job.get("iid") != iid or job["status"] != "done":
            raise HTTPException(400, "넣을 정리가 없어요")
        head = f"— Claude {'정리' if not job['q'] else '답: ' + job['q']} ({time.strftime('%m.%d', time.localtime(clock.now()))})"
        body = ((it["note"] or "").rstrip() + "\n\n" if it["note"] else "") + head + "\n" + job["text"].strip()
        ingest.set_note(iid, body[:20000])
        r = drawer(request, iid)
        r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/items/{iid}/todos", response_class=HTMLResponse)
    def todos_propose(iid: int, jid: str = Form(...)):
        job = ask.jobs.get(jid)
        if not job or job.get("iid") != iid:
            raise HTTPException(400)
        n = deadlines.propose(iid, job.get("todos") or [])
        job["todos"] = []
        msg = f"확인 탭에 {n}개 올렸어요" if n else "이미 올라가 있어요"
        return HTMLResponse(f'<span class="fine">{msg}</span>', headers={"HX-Trigger": "sc-changed"})

    @app.get("/f/review", response_class=HTMLResponse)
    def review(request: Request):
        items = store.list(limit=100, review=True, light=True)
        return tpl.TemplateResponse(request, "_review.html", ctx(request, items=items, dl=proposal_rows(), info=store.review_info([i["id"] for i in items]),
                                                                 subs=subs.pending(), songs=music.pending(),
                                                                 to_phone=phone.lms_waiting() if phone else []))

    @app.get("/f/due", response_class=HTMLResponse)
    def due(request: Request):
        return tpl.TemplateResponse(request, "_due.html", ctx(request, dl=due_list()))

    @app.get("/f/item/{iid}", response_class=HTMLResponse)
    def item_fragment(request: Request, iid: int):
        it = store.get(iid)
        if not it:
            return HTMLResponse('<p class="muted pad">지워진 자료예요.</p>')
        media = music.view(iid) if it["kind"] == "linked" else None
        return tpl.TemplateResponse(request, "_item.html", ctx(request, it=it, media=media, here=same_mac(request)))

    @app.get("/f/sub/{sub_id}", response_class=HTMLResponse)
    def sub_fragment(request: Request, sub_id: int):
        cat, sub = store.sub_path(sub_id)
        items = store.list(limit=300, sub_id=sub_id, light=True)
        card = about_card(store.category_about(sub_id))   # 소개 카드(12/03): 무엇인지·단계·다음 할 일·Claude Code로 이어 하기
        cid = music.song_by_sub(sub_id)                   # 곡 위성: 곡 파일(버전·재생)을 맨 위에, 나머지는 '관련 자료'
        s = music.song(cid) if cid else None
        if s:
            mine = {f["item_id"] for ln in s["lines"] for f in ln["files"]}
            items = [it for it in items if it["id"] not in mine]
        return tpl.TemplateResponse(request, "_sub.html", ctx(request, cat=cat, sub=sub, sub_id=sub_id, items=items, card=card,
                                                              s=s, here=same_mac(request)))

    # ---------- 비서 ----------
    @app.get("/f/brief", response_class=HTMLResponse)
    def brief_fragment(request: Request):
        """일정 탭 맨 위(12/03 넣기 탭에서 옮김): 아침 브리핑(5시부터), 주간 회고(일요일 18시 ~ 월요일). 없으면 지금 만듦."""
        cards = []
        for kind in ("weekly", "morning"):
            if brief.visible(kind):
                cards.append({**brief.start(kind, bg), "kind": kind})   # 있으면 그대로, 없거나 멈췄으면 새로
        past = not any(c["kind"] == "weekly" for c in cards) and bool(brief.weeklies())
        return tpl.TemplateResponse(request, "_brief.html", ctx(request, cards=cards, run=any(c["status"] == "run" for c in cards), past=past))

    @app.get("/f/weekly", response_class=HTMLResponse)
    def weekly_fragment(request: Request, i: int = 0):
        """지난 주간 회고 다시 보기: i=0 가장 최근, 1 그 전 … (i<0이면 닫기)."""
        ws = brief.weeklies()
        if i < 0 or not ws:
            return HTMLResponse("")
        i = min(i, len(ws) - 1)
        return tpl.TemplateResponse(request, "_weekly.html", ctx(request, w=ws[i], i=i, n=len(ws)))

    @app.post("/api/brief/{kind}", response_class=HTMLResponse)
    def brief_again(request: Request, kind: str):
        if kind not in ("morning", "weekly"):
            raise HTTPException(404)
        brief.start(kind, bg, force=True)
        return brief_fragment(request)

    @app.get("/f/prep/{eid}", response_class=HTMLResponse)
    def prep_fragment(request: Request, eid: int):
        e = store.get_event(eid)
        if not e:
            raise HTTPException(404)
        p = prep.get(eid)
        if p and p.get("status") == "run" and not running(p, clock.now()):
            p = None          # 멈춘 '만드는 중' → 다시 받기 버튼
        return tpl.TemplateResponse(request, "_prep.html", ctx(request, e=e, p=p, todos=prep.todos(eid) if p else []))

    @app.post("/api/prep/{eid}", response_class=HTMLResponse)
    def prep_start(request: Request, eid: int):
        if not prep.start(eid, bg, force=True):
            raise HTTPException(404)
        return prep_fragment(request, eid)

    @app.post("/api/prep/{eid}/todos", response_class=HTMLResponse)
    def prep_todos(eid: int):
        n = prep.propose(eid)
        msg = f"확인 탭에 {n}개 올렸어요" if n else "올릴 새 할 일이 없어요"
        return HTMLResponse(f'<span class="fine">{msg}</span>', headers={"HX-Trigger": "sc-changed"})

    @app.get("/f/chat", response_class=HTMLResponse)
    def chat_fragment(request: Request):
        return tpl.TemplateResponse(request, "_chat.html", ctx(request, history=chat.history()))

    @app.post("/f/chat", response_class=HTMLResponse)
    def chat_send(request: Request, q: str = Form(...)):
        q = q.strip()[:500]
        if not q:
            raise HTTPException(400, "빈 질문")
        jid = chat.start(q, ask_submit)
        return tpl.TemplateResponse(request, "_chat_turn.html", ctx(request, q=q, job=ask.jobs[jid]))

    @app.post("/api/chat/clear", response_class=HTMLResponse)
    def chat_clear(request: Request):
        chat.clear()
        return chat_fragment(request)

    @app.get("/f/maplist", response_class=HTMLResponse)
    def maplist_fragment(request: Request):
        """지도 옆 '목록으로 보기': 대분류 › 소분류 › 자료(새것 먼저). 많아져도 지도 대신 훑을 수 있게."""
        items = store.list(limit=100_000, light=True)
        by_sub: dict[int, list] = {}
        for it in items:
            by_sub.setdefault(it["sub_id"], []).append(it)
        groups = [dict(name=c["name"], count=c["count"], subs=[dict(id=sb["id"], name=sb["name"], docs=by_sub.get(sb["id"], [])) for sb in c["subs"]])
                  for c in store.tree()]
        return tpl.TemplateResponse(request, "_maplist.html", ctx(request, groups=groups, total=len(items)))

    @app.get("/f/cal", response_class=HTMLResponse)
    def cal_fragment(request: Request, ym: str = "", d: str = ""):
        return tpl.TemplateResponse(request, "_cal.html", ctx(request, m=cal.month(ym or None, d or None)))

    @app.get("/f/event/{eid}", response_class=HTMLResponse)
    def event_fragment(request: Request, eid: int):
        e = cal.view(eid)
        if not e:
            return HTMLResponse('<p class="fine pad">지워진 일정이에요</p>')
        related = [r["item"] for r in search.run(e["title"])["results"][:3]]   # 일정 이름과 닿는 자료
        return tpl.TemplateResponse(request, "_event.html", ctx(request, e=e, related=related))

    @app.post("/proposals/{pid}/ok", response_class=HTMLResponse)
    def proposal_ok(pid: int, remember: int = Form(0)):
        """승인: [이번만](remember=0) · [앞으로 자동 허용](remember=1, 같은 출처·같은 일은 다음부터 바로)."""
        if remember:
            try:
                autoallow.remember(pid)
            except ValueError as e:
                raise HTTPException(400, str(e))
        p = store.get_proposal(pid)
        if p and p["action"] in ("group_song", "attach_to_song"):     # 곡 카드: 묶기·붙이기(한 op)
            try:
                music.approve(pid)
            except ValueError as e:                     # 이미 다른 곡 카드에 든 파일 → 제안은 닫혔으니 목록만 새로
                return HTMLResponse("", headers={"HX-Trigger": json.dumps({"sc-changed": True, "sc-toast": {"text": str(e)}})})
            return HTMLResponse("", headers={"HX-Trigger": "sc-changed"})
        if p and p["action"] == "create_subcategory":     # 새 소분류: 만들고 자료를 옮김(한 op)
            try:
                subs.approve(pid)
            except ValueError as e:
                raise HTTPException(400, str(e))
            sync_rules()
            return HTMLResponse("", headers={"HX-Trigger": "sc-changed"})
        deadlines.approve(pid)
        phone_kick()
        return HTMLResponse("", headers={"HX-Trigger": '{"sc-changed": true, "sc-cal": true}'})

    def backup_ctx(show_pw: bool = False) -> dict:
        from ..backup import backups, password
        lst = backups(data_dir)
        last = float(store.get_setting("backup_at", "0") or 0)
        pw = password(bk_secrets, create=False)[0] if show_pw else None
        fail_n, fail_note = bk_watch.state()
        return dict(n=len(lst), last=ago(last, clock.now()) if last else "아직 안 함", fail_n=fail_n, fail_note=fail_note,
                    offsite=store.get_setting("backup_offsite") == "1",
                    off_last=ago(float(store.get_setting("backup_offsite_at", "0") or 0), clock.now()) if store.get_setting("backup_offsite_at") else "",
                    pw=pw)

    @app.get("/f/backup", response_class=HTMLResponse)
    def backup_fragment(request: Request):
        return tpl.TemplateResponse(request, "_backup.html", ctx(request, bk=backup_ctx()))

    @app.post("/api/backups/run", response_class=HTMLResponse)
    def backup_run(request: Request):
        try:
            sched.note("backup", "ok", job_backup())
        except Exception as e:
            sched.note("backup", "failed", str(e)[:120])
            raise HTTPException(500, f"백업 실패: {e}")
        return backup_fragment(request)

    @app.post("/api/backups/password", response_class=HTMLResponse)
    def backup_password(request: Request):
        """바깥 사본용 암호 만들기(이미 있으면 그대로) → 한 번 보여 줌. 사용자가 적어 둔 뒤 [적어 뒀어요]로 켬."""
        from ..backup import password
        if store.get_setting("backup_offsite") == "1":
            raise HTTPException(400, "이미 켜져 있어요. 암호는 키체인 접근에서 볼 수 있어요")
        password(bk_secrets, create=True)
        return tpl.TemplateResponse(request, "_backup.html", ctx(request, bk=backup_ctx(show_pw=True)))

    @app.post("/api/backups/offsite", response_class=HTMLResponse)
    def backup_offsite(request: Request, on: int = Form(1)):
        from ..backup import password
        if on and not password(bk_secrets, create=False)[0]:
            raise HTTPException(400, "암호를 먼저 만들어요")
        store.set_setting("backup_offsite", "1" if on else "0")
        return backup_fragment(request)

    @app.get("/f/autoallow", response_class=HTMLResponse)
    def autoallow_fragment(request: Request):
        rows = [dict(r, label=ACTION_LABEL.get(r["action"], r["action"]), when=ago(r["last_used_at"], clock.now()) if r["last_used_at"] else "아직 안 씀")
                for r in store.auto_rules()]
        return tpl.TemplateResponse(request, "_autoallow.html", ctx(request, rules=rows, paused=autoallow.paused()))

    @app.post("/api/auto-allow/{rid}", response_class=HTMLResponse)
    def autoallow_toggle(request: Request, rid: int, on: int = Form(0)):
        """자동 허용 끄기·다시 켜기(브라우저 화면에서만: 같은 출처 검사가 앞에서 막음)."""
        store.set_auto_rule(rid, bool(on))
        return autoallow_fragment(request)

    @app.post("/proposals/{pid}/no", response_class=HTMLResponse)
    def proposal_no(pid: int):
        p = store.get_proposal(pid)
        act = p["action"] if p else ""
        (subs.dismiss if act == "create_subcategory" else music.dismiss if act in ("group_song", "attach_to_song") else deadlines.dismiss)(pid)
        return HTMLResponse("", headers={"HX-Trigger": "sc-changed"})

    @app.post("/events/{eid}/done", response_class=HTMLResponse)
    def event_done(eid: int, undo: int = Form(0)):
        store.update_event(eid, clock.now(), done_at=None if undo else clock.now())
        phone_kick()
        return HTMLResponse("", headers={"HX-Trigger": '{"sc-changed": true, "sc-cal": true}'})

    @app.post("/api/lms")
    def lms_set(url: str = Form("")):
        try:
            lms.set_url(url)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not url.strip():
            return {"ok": True, "note": "연결 끊음"}
        try:
            return lms.sync()
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/lms/sync")
    def lms_sync():
        try:
            r = lms.sync()
        except ValueError as e:
            raise HTTPException(400, str(e))
        if lmsw.token():                       # 가져온 김에 제출 확인도
            d = lmsw.check()
            if d.get("done"):
                phone_kick()
                r["note"] += f" · 제출 확인 {d['done']}개 끝냄"
        return r

    # 제출 확인: 비밀번호는 LMS에만 보내고 버림(로그에도 안 남김), 앱 열쇠만 키체인에
    @app.get("/f/lms-sub", response_class=HTMLResponse)
    def lms_sub_fragment(request: Request, err: str = ""):
        return tpl.TemplateResponse(request, "_lms_sub.html", ctx(request, lw=lmsw.status(), err=err))

    @app.post("/api/lms/login", response_class=HTMLResponse)
    def lms_login(request: Request, username: str = Form(""), password: str = Form("")):
        try:
            r = lmsw.login(username, password)
        except ValueError as e:
            return lms_sub_fragment(request, err=str(e))
        finally:
            password = ""
        if r.get("done"):
            phone_kick()
        resp = lms_sub_fragment(request)
        resp.headers["HX-Trigger"] = json.dumps({"sc-changed": True, "sc-cal": True})
        return resp

    @app.post("/api/lms/check", response_class=HTMLResponse)
    def lms_check(request: Request):
        try:
            r = lmsw.check()
        except ValueError as e:
            return lms_sub_fragment(request, err=str(e))
        if r.get("done"):
            phone_kick()
        resp = lms_sub_fragment(request)
        resp.headers["HX-Trigger"] = json.dumps({"sc-changed": True, "sc-cal": True})
        return resp

    @app.post("/api/lms/logout", response_class=HTMLResponse)
    def lms_logout(request: Request):
        lmsw.logout()
        return lms_sub_fragment(request)

    # ---------- 아이폰 달력 ----------
    def need_phone() -> PhoneCalendar:
        if not phone:
            raise HTTPException(404, "이 맥에선 아이폰 달력을 쓸 수 없어요")
        return phone

    @app.get("/f/phone", response_class=HTMLResponse)
    def phone_fragment(request: Request):
        return tpl.TemplateResponse(request, "_phone.html", ctx(request, phone=need_phone().state()))

    @app.post("/api/phone/connect")
    def phone_connect():
        """맥 '캘린더 접근' 허용 창 → 사용자가 허용하면 켜고 바로 맞춤(답할 때까지 기다림)."""
        try:
            return need_phone().connect()
        except CalendarError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/phone/sync")
    def phone_sync():
        try:
            need_phone().sync()
        except CalendarError as e:
            raise HTTPException(400, str(e))
        return phone.state()

    @app.post("/api/phone/off")
    def phone_off():
        need_phone().disconnect()
        return phone.state()

    @app.post("/api/phone/push")
    def phone_push(on: str = Form("")):
        need_phone().set_push(bool(on))
        return phone_sync()

    @app.post("/api/phone/cals")
    def phone_cals(shown: list[str] = Form([])):
        need_phone().set_shown(shown)
        return phone_sync()

    @app.post("/api/phone/settings")
    def phone_settings():
        """권한을 껐을 때: 시스템 설정 › 개인정보 보호 › 캘린더를 엶."""
        subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Calendars"], check=False, timeout=10)
        return {"ok": True}

    @app.post("/phone/lms", response_class=HTMLResponse)
    def phone_lms(ids: str = Form(""), ok: int = Form(0)):
        """확인 탭: 미리 본 LMS 마감만 아이폰 '스타컴퍼스' 달력에 넣기(또는 이번 것들은 안 넣기)."""
        n = need_phone().decide_lms([int(x) for x in re.findall(r"\d+", ids)], bool(ok))
        if n and ok:
            phone_kick()
        return HTMLResponse("", headers={"HX-Trigger": "sc-changed"})

    @app.post("/api/events")
    def add_event(text: str = Form(...), day: str = Form("")):
        try:
            r = cal.quick_add(text, day)
        except ValueError as ex:
            raise HTTPException(400, str(ex))
        phone_kick()
        return r

    @app.post("/events/{eid}", response_class=HTMLResponse)
    def update_event(request: Request, eid: int, title: str = Form(""), day: str = Form(...), start: str = Form(""),
                     end: str = Form(""), all_day: str = Form(""), note: str = Form("")):
        ev = store.get_event(eid)
        if ev and ev["provider"] == "icloud":
            raise HTTPException(400, "아이폰 일정은 아이폰 달력에서 고쳐요")
        try:
            cal.update(eid, title, day, start, end, bool(all_day), note)
        except ValueError:
            raise HTTPException(400, "날짜나 시간이 이상해요")
        phone_kick()
        r = event_fragment(request, eid)
        r.headers["HX-Trigger"] = "sc-cal"
        return r

    @app.post("/events/{eid}/delete", response_class=HTMLResponse)
    def delete_event(eid: int):
        ev = store.get_event(eid)
        if ev and ev["provider"] == "icloud":
            raise HTTPException(400, "아이폰 일정은 아이폰 달력에서 지워요")
        store.delete_event(eid, clock.now())
        phone_kick()
        return HTMLResponse("", headers={"HX-Trigger": '{"sc-cal": true, "sc-close": true}'})

    @app.get("/items/{iid}")
    def item_page(iid: int):
        return RedirectResponse(f"/#item={iid}")

    @app.get("/api/counts")
    def api_counts():
        c = store.counts()
        with store.conn() as db:
            c["version"] = db.execute("SELECT COALESCE(MAX(updated_at), 0) || ':' || COUNT(*) FROM items").fetchone()[0] + ":" + str(
                db.execute("""SELECT COALESCE(MAX(id), 0) FROM ops WHERE kind LIKE 'item_%' OR kind LIKE 'category_%'
                              OR kind IN ('proposal_approve', 'revert')""").fetchone()[0])   # 분류 옮김·만들기도 지도에
            c["cal_version"] = db.execute("SELECT COALESCE(MAX(updated_at), 0) || ':' || COUNT(*) FROM events").fetchone()[0] + \
                ":" + str(db.execute("SELECT COUNT(*) FROM proposals WHERE status='pending'").fetchone()[0])
            # 지도 갱신은 '방금 넣은 것'만 기다림(12/03): 예전엔 정리 중이 하나라도 있으면 안 그렸는데, 끝나지 않는 자료 하나 때문에
            # 새 자료가 날아드는 연출·지도 갱신이 통째로 멈췄음 → 화면이 자기가 넣은 id와 막 생긴 것(3분 안)만 기다림
            busy = "deleted_at IS NULL AND 'pending' IN (extract_state, ai_state, index_state)"
            c["working_ids"] = [r[0] for r in db.execute(f"SELECT id FROM items WHERE {busy} ORDER BY id DESC LIMIT 200")]
            c["fresh_working"] = db.execute(f"SELECT COUNT(*) FROM items WHERE {busy} AND created_at > ?", (clock.now() - 180,)).fetchone()[0]
        c["check"] = check_count()
        c["due"] = due_count()
        return c

    @app.get("/items/{iid}/original")
    def original(iid: int, download: int = 0):
        it = store.get(iid)
        if not it:
            raise HTTPException(404)
        if it["kind"] == "link":
            return RedirectResponse(it["source_url"])
        if it["kind"] == "linked":           # 연결 파일: 재생할 수 있는 음원·영상만(로직 패키지는 '로직에서 열기')
            return RedirectResponse(f"/items/{iid}/media")
        if not it["file_path"] or not os.path.exists(it["file_path"]):
            raise HTTPException(404, "원본 파일이 없어요")
        return FileResponse(it["file_path"], filename=it["file_name"], media_type=it["mime"], headers=file_headers(it["mime"]),
                            content_disposition_type="attachment" if download else "inline")

    # ---------- 음악: 연결 파일·곡 카드 (v0.2, SRS §6.10) ----------
    @app.get("/items/{iid}/media")
    def media(iid: int):
        """음원·영상 재생(범위 요청 됨: 앞뒤로 건너뛰기). 맥에 있는 원본 → 없으면 보관한 작은 사본."""
        got = music.media_file(iid)
        if not got:
            raise HTTPException(404, "맥에 내려와 있지 않아요")
        return FileResponse(got[0], media_type=got[1], headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/f/media/{iid}", response_class=HTMLResponse)
    def media_fragment(request: Request, iid: int):
        waiting = music.poll(iid)
        v = music.view(iid)
        if not v:
            return HTMLResponse("")
        return tpl.TemplateResponse(request, "_media.html", ctx(request, iid=iid, m=v, waiting=waiting))

    @app.post("/items/{iid}/fetch", response_class=HTMLResponse)
    def media_fetch(request: Request, iid: int):
        """iCloud에만 있는 음원: 받기를 부탁하고, 받는 동안 3초마다 다시 봄."""
        waiting = music.fetch(iid)
        v = music.view(iid)
        if not v:
            raise HTTPException(404)
        return tpl.TemplateResponse(request, "_media.html", ctx(request, iid=iid, m=v, waiting=waiting))

    @app.post("/items/{iid}/open")
    def open_in_app(request: Request, iid: int):
        """로직에서 열기(이 맥에서 접속했을 때만). iCloud에만 있으면 맥이 받아서 엶."""
        if not same_mac(request):
            raise HTTPException(403, "이 맥에서만 열 수 있어요")
        row = music.link_row(iid)
        if not row or not os.path.exists(row["path"]):
            raise HTTPException(404, "원본이 없어요")
        subprocess.run(["open", row["path"]], check=False, timeout=10)
        return {"ok": True}

    @app.get("/f/song/{cid}", response_class=HTMLResponse)
    def song_fragment(request: Request, cid: int):
        s = music.song(cid)
        if not s:
            return HTMLResponse('<p class="muted pad">풀린 곡 카드예요.</p>')
        return tpl.TemplateResponse(request, "_song.html", ctx(request, s=s, here=same_mac(request)))

    @app.post("/songs/{cid}/rename", response_class=HTMLResponse)
    def song_rename(request: Request, cid: int, title: str = Form(...)):
        try:
            music.rename_song(cid, title)
        except ValueError as e:
            raise HTTPException(400, str(e))
        r = song_fragment(request, cid)
        r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/songs/{cid}/remove", response_class=HTMLResponse)
    def song_remove(cid: int):
        try:
            r = music.remove_song(cid)
        except ValueError as e:
            raise HTTPException(400, str(e))
        op = store.ops(limit=1)
        msg = f"곡 위성을 풀었어요. 파일은 ‘{r['moved_to']}’로 옮겼어요." if r["moved_to"] else "곡 카드를 풀었어요. 자료는 그대로예요."
        return HTMLResponse(f'<p class="muted pad">{html.escape(msg)}</p>',
                            headers={"HX-Trigger": json.dumps({"sc-changed": True, "sc-toast": {"text": "곡 위성을 풀었어요" if r["moved_to"] else "곡 카드를 풀었어요",
                                                                                                "op": op[0]["id"] if op else None}})})

    @app.get("/f/music", response_class=HTMLResponse)
    def music_fragment(request: Request):
        last = music.last()
        return tpl.TemplateResponse(request, "_music.html", ctx(request, folders=music.folders(), keep=music.keep_copies(),
                                                                songs=music.songs(), last=last))

    @app.post("/api/music/folders", response_class=HTMLResponse)
    def music_add_folder(request: Request, path: str = Form(...)):
        try:
            music.add_folder(path)
        except ValueError as e:
            raise HTTPException(400, str(e))
        bg(music.scan_all)
        return music_fragment(request)

    @app.post("/api/music/folders/{fid}/delete", response_class=HTMLResponse)
    def music_remove_folder(request: Request, fid: int):
        music.remove_folder(fid)
        return music_fragment(request)

    @app.post("/api/music/keep", response_class=HTMLResponse)
    def music_keep(request: Request, on: int = Form(1)):
        store.set_setting("music_keep", "1" if on else "0")
        return music_fragment(request)

    @app.post("/api/music/scan", response_class=HTMLResponse)
    def music_scan(request: Request):
        note = music.scan_all()
        r = music_fragment(request)
        r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/api/link")
    def link_file(path: str = Form(...)):
        """Finder 빠른 동작 '스타컴퍼스에 연결'(단축어가 경로만 보냄). 홈 폴더 안 음악 파일만."""
        p = os.path.realpath(os.path.expanduser(path.strip()))
        home = os.path.realpath(os.path.expanduser("~")) + os.sep
        if not p.startswith(home):
            raise HTTPException(400, "내 홈 폴더 안 파일만 연결할 수 있어요")
        try:
            iid = music.link(p, channel="finder")
        except ValueError as e:
            raise HTTPException(400, str(e))
        music.propose()
        return {"id": iid}

    @app.post("/items/{iid}/reveal")
    def reveal(request: Request, iid: int):
        """파일 위치: Finder에서 그 파일을 골라 보여 줌(맥에서 도는 프로토타입 전용). 스타컴퍼스 파일 폴더 안 + 연결 파일."""
        it = store.get(iid)
        row = music.link_row(iid) if it and it["kind"] == "linked" else None
        if row:
            if not same_mac(request):
                raise HTTPException(403, "이 맥에서만 열 수 있어요")
            if not os.path.exists(row["path"]):
                raise HTTPException(404, "원본 파일이 없어요")
            subprocess.run(["open", "-R", row["path"]], check=False, timeout=10)
            return {"ok": True}
        files_root = os.path.realpath(ingest.files_dir) + os.sep
        if not it or not it["file_path"] or not os.path.realpath(it["file_path"]).startswith(files_root) or not os.path.exists(it["file_path"]):
            raise HTTPException(404, "원본 파일이 없어요")
        subprocess.run(["open", "-R", it["file_path"]], check=False, timeout=10)
        return {"ok": True}

    @app.get("/items/{iid}/cover")
    def cover(iid: int):
        """링크 자료(인스타)의 표지 사진. 스타컴퍼스 파일 폴더 안의 사진만."""
        it = store.get(iid)
        files_root = os.path.realpath(ingest.files_dir) + os.sep
        if not it or not it["file_path"] or not (it["mime"] or "").startswith("image/") \
                or not os.path.realpath(it["file_path"]).startswith(files_root) or not os.path.exists(it["file_path"]):
            raise HTTPException(404)
        return FileResponse(it["file_path"], media_type=it["mime"], headers=file_headers(it["mime"]))

    # ---------- 동작 ----------
    @app.post("/api/text")
    def add_text(text: str = Form(...), as_note: int = Form(0), private: int = Form(0)):
        try:
            iid, dup = ingest.save_text(text, as_note=bool(as_note), private=bool(private))
        except ValueError as e:
            raise HTTPException(400, str(e))
        r = None if dup else deadlines.memo(iid)       # 메모 속 기한은 바로 달력에 → 알림에 [되돌리기]
        return {"id": iid, "dup": dup, "events": [dict(title=e["title"], day=e["day"]) for e in r["events"]] if r else [],
                "op": r["op"] if r else None}

    @app.post("/api/ai-calls")
    def record_tool_call(task: str = Form(...), model: str = Form(""), sec: float = Form(0.0), tok_in: int = Form(0),
                         tok_out: int = Form(0), cache_read: int = Form(0), cost: float = Form(0.0)):
        """밖 도구(tools/project_status.py 등)가 직접 부른 Claude도 ⚙ 사용량·5시간 예산에 셈(정리 줄로)."""
        if not re.fullmatch(r"[a-z_]{1,32}", task) or not re.fullmatch(r"[a-z0-9.\-]{0,48}", model):
            raise HTTPException(400, "작업·모델 이름이 이상해요")
        clamp = lambda v, hi: max(0, min(v, hi))
        store.record_ai_call(clock.now(), "tool_" + task, model or None, "bg", clamp(sec, 3600),
                             {"input": clamp(tok_in, 10**7), "output": clamp(tok_out, 10**7), "cache_read": clamp(cache_read, 10**8)},
                             clamp(cost, 100))
        return {"ok": True}

    @app.post("/api/docs")
    def new_doc(title: str = Form(""), body: str = Form(""), private: int = Form(0)):
        """새 문서(D36): 직접 쓴 마크다운."""
        try:
            return {"id": ingest.write_doc(title, body, private=bool(private))}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/f/newdoc", response_class=HTMLResponse)
    def newdoc_fragment(request: Request):
        return tpl.TemplateResponse(request, "_newdoc.html", ctx(request))

    @app.post("/items/{iid}/doc", response_class=HTMLResponse)
    def doc_edit(request: Request, iid: int, title: str = Form(""), body: str = Form("")):
        try:
            ingest.edit_doc(iid, title, body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        r = drawer(request, iid)
        r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/api/files")
    async def add_files(files: list[UploadFile] = File(...), private: int = Form(0)):
        ids, events, dups = [], 0, []
        for f in files[:50]:
            data = await f.read()
            if (f.filename or "").lower().endswith(".ics"):   # 달력 파일은 일정으로 가져옴
                try:
                    events += lms.import_ics(data.decode("utf-8", "replace"), "ics")["added"]
                except Exception:
                    raise HTTPException(400, "달력 파일을 읽지 못했어요")
                continue
            try:
                iid, dup = ingest.save_file(f.filename or "file", data, private=bool(private))
            except ValueError as e:
                raise HTTPException(400, str(e))
            (dups if dup else ids).append(iid)
        return {"ids": ids, "events": events, "dups": dups}

    @app.get("/api/enter")
    def enter_mode(text: str = ""):
        return {"mode": decide_enter(text)}

    def drawer(request: Request, iid: int, changed: bool = True):
        r = item_fragment(request, iid)
        if changed:
            r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/items/{iid}/move", response_class=HTMLResponse)
    def move(request: Request, iid: int, sub_id: int = Form(...)):
        ingest.move(iid, sub_id)
        return drawer(request, iid)

    @app.post("/items/{iid}/ok", response_class=HTMLResponse)
    def ok(request: Request, iid: int):
        store.resolve_review(iid, clock.now())
        return drawer(request, iid)

    @app.post("/items/{iid}/note", response_class=HTMLResponse)
    def note(request: Request, iid: int, body: str = Form("")):
        ingest.set_note(iid, body)
        return drawer(request, iid)

    @app.post("/items/{iid}/summary", response_class=HTMLResponse)
    def summary_edit(request: Request, iid: int, body: str = Form("")):
        if body.strip():
            ingest.set_summary(iid, body)
        return drawer(request, iid)

    @app.post("/items/{iid}/tags", response_class=HTMLResponse)
    def tags_edit(request: Request, iid: int, tags: str = Form("")):
        ingest.set_tags(iid, [t.strip().lstrip("#") for t in re.split(r"[,，\n]", tags)])
        return drawer(request, iid)

    @app.post("/items/{iid}/private", response_class=HTMLResponse)
    def make_private(request: Request, iid: int, on: int = Form(1)):
        """나중에 비공개로 바꾸기(Claude 결과 지움) / 풀기(다시 정리)."""
        store.set_private(iid, bool(on), clock.now())
        if not on:
            queue.put(iid, P_RETRY) if pool else safe_process(iid)
        r = drawer(request, iid)
        r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/items/{iid}/refetch", response_class=HTMLResponse)
    def refetch(request: Request, iid: int):
        """링크 본문 다시 받기 → 다시 정리(뒤에서)."""
        try:
            ingest.refetch(iid)
        except ValueError as e:
            raise HTTPException(400, str(e))
        r = drawer(request, iid)
        r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/items/{iid}/fresh", response_class=HTMLResponse)
    def fresh(request: Request, iid: int):
        """오래된 정보 경고 끄기('아직 유효', FR-U6). 이력에 남아 되돌릴 수 있음."""
        store.set_override(iid, "stale_ok", "1", clock.now())
        return drawer(request, iid)

    @app.post("/items/{iid}/title", response_class=HTMLResponse)
    def title(request: Request, iid: int, title: str = Form(...)):
        if title.strip():
            ingest.set_title(iid, title)
        return drawer(request, iid)

    @app.post("/items/{iid}/delete", response_class=HTMLResponse)
    def delete(iid: int):
        """지우기 = 휴지통으로(30일). 알림에 [되돌리기](op 되돌리기)."""
        ingest.trash(iid)
        op = store.ops(limit=1)[0]["id"] if store.ops(limit=1) else None
        trig = {"sc-changed": True, "sc-close": True, "sc-toast": {"text": "휴지통으로 옮겼어요 · 30일 뒤 지워져요", "op": op}}
        return HTMLResponse("", headers={"HX-Trigger": json.dumps(trig)})   # 헤더는 라틴-1만 → 한글은 \\u로

    @app.get("/f/trash", response_class=HTMLResponse)
    def trash_fragment(request: Request):
        now = clock.now()
        rows = [dict(r, left=max(0, int(store.TRASH_DAYS - (now - r["deleted_at"]) / 86400))) for r in store.trashed()]
        return tpl.TemplateResponse(request, "_trash.html", ctx(request, rows=rows))

    @app.post("/trash/{iid}/restore", response_class=HTMLResponse)
    def trash_restore(request: Request, iid: int):
        store.restore(iid, clock.now())
        r = trash_fragment(request)
        r.headers["HX-Trigger"] = "sc-changed"
        return r

    @app.post("/trash/{iid}/purge", response_class=HTMLResponse)
    def trash_purge(request: Request, iid: int):
        """지금 영구 삭제(사용자가 직접): 원본 파일까지."""
        if any(r["id"] == iid for r in store.trashed(limit=10000)):
            ingest.delete(iid)
        return trash_fragment(request)

    @app.post("/review/{iid}", response_class=HTMLResponse)
    def review_answer(request: Request, iid: int, sub_id: int = Form(...), pick: int | None = Form(None)):
        sub_id = pick or sub_id                     # 후보 버튼을 누르면 그 분류(FR-K5), 아니면 고른 칸
        it = store.get(iid)
        if it and it["sub_id"] != sub_id:
            ingest.move(iid, sub_id)
        else:
            store.resolve_review(iid, clock.now())
        return HTMLResponse("", headers={"HX-Trigger": "sc-changed"})

    @app.post("/api/categories")
    def add_category(name: str = Form(...), parent_id: str = Form("")):
        try:
            made = store.add_category(name, int(parent_id) if parent_id.strip() else None, clock.now())
        except ValueError as e:
            raise HTTPException(400, str(e))
        if hasattr(ingest.enricher, "add_rule"):
            ingest.enricher.add_rule(made["cat"], made["sub"])
        return made

    @app.post("/api/categories/{cid}/delete")
    def delete_category(cid: int):
        """분류 지우기: 자료는 '기타'(소분류면 같은 대분류의 '모음')로 옮기고 분류만 지움."""
        try:
            r = store.delete_category(cid, clock.now())
        except ValueError as e:
            raise HTTPException(400, str(e))
        sync_rules()
        return r

    def sync_rules() -> None:
        """분류가 바뀌면(만들기·지우기·되돌리기) 낱말 규칙을 지금 분류에 맞춤(Claude는 매번 지금 분류 목록을 받음)."""
        for e in (ingest.enricher, ingest.fallback):
            if hasattr(e, "sync_rules"):
                e.sync_rules([(c["name"], sb["name"]) for c in store.tree() for sb in c["subs"]], store.user_subs())

    music.on_tree = sync_rules          # 곡 위성을 만들거나 지움

    @app.post("/api/ops/{op_id}/revert")
    def revert_op(op_id: int):
        """기록 하나(op)를 통째로 되돌림. 그 뒤 같은 칸이 또 바뀌었으면 거절(겹친 칸을 알려 줌)."""
        try:
            r = store.revert(op_id, clock.now())
        except ValueError as e:
            raise HTTPException(400, str(e))
        m = r["meta"]
        if r["kind"].startswith("category_"):
            sync_rules()
        if any(k in r["kind"] for k in ("event", "proposal", "sync", "import")):
            phone_kick()
        out = dict(op_id=r["op_id"], kind=r["kind"], items=r["items"])
        if r["kind"] == "category_delete" and not r["redo"]:   # 화면: 행성이 다시 자라나고 자료도 제자리로
            out.update(name=m["name"], top=m["top"], id=m["id"])
        return out

    @app.get("/api/ops")
    def list_ops(item: int | None = None, limit: int = 30):
        return store.ops(limit=min(limit, 200), item_id=item)

    @app.get("/f/catlist", response_class=HTMLResponse)
    def cat_list(request: Request):
        """+ 팝업 아래 분류 목록: 지우면 자료가 어디로 가는지 함께."""
        groups = []
        cats = store.tree()
        for ci, c in enumerate(cats):
            subs = []
            if len(c["subs"]) > 1:   # 소분류가 '모음' 하나뿐이면 대분류로 지우면 됨
                for si, sb in enumerate(c["subs"]):
                    others = [x for x in c["subs"] if x["id"] != sb["id"]]
                    dest = next((x for x in others if x["name"] == "모음"), others[0])
                    subs.append(dict(id=sb["id"], name=sb["name"], n=sb["count"], top=False, hint=sb["hint"], about=sb["about"], pos=si, npos=len(c["subs"]),
                                     can=(c["name"], sb["name"]) != FALLBACK, to=f"{c['name']} › {dest['name']}"))
            groups.append(dict(id=c["id"], name=c["name"], n=c["count"], top=True, can=c["name"] != FALLBACK[0], to=FALLBACK[0], subs=subs, hint=c["hint"], about=c["about"],   # 순서(↑↓)는 기타도
                               pos=ci, npos=len(cats)))
        tree = store.tree()
        tops = [dict(id=c["id"], name=c["name"]) for c in tree]
        allsubs = [dict(id=sb["id"], label=f"{c['name']} › {sb['name']}", parent=c["id"]) for c in tree for sb in c["subs"]]
        return tpl.TemplateResponse(request, "_catlist.html", ctx(request, groups=groups, tops=tops, allsubs=allsubs))

    def cat_edit(fn, *a):
        try:
            r = fn(*a, clock.now())
        except ValueError as e:
            raise HTTPException(400, str(e))
        sync_rules()
        return r

    @app.post("/api/categories/{cid}/rename")
    def cat_rename(cid: int, name: str = Form(...)):
        return cat_edit(store.rename_category, cid, name)

    @app.post("/api/categories/{cid}/move")
    def cat_move(cid: int, parent_id: int = Form(...)):
        return cat_edit(store.move_category, cid, parent_id)

    @app.post("/api/categories/{cid}/hint")
    def cat_hint(cid: int, hint: str = Form("")):
        return cat_edit(store.set_category_hint, cid, hint)

    @app.post("/api/categories/{cid}/order")
    def cat_order(cid: int, pos: int = Form(...)):
        return cat_edit(store.place_category, cid, pos)

    @app.post("/api/categories/{cid}/about")
    def cat_about(cid: int, about: str = Form("")):
        return cat_edit(store.set_category_about, cid, about)

    @app.post("/api/categories/{cid}/merge")
    def cat_merge(cid: int, into: int = Form(...)):
        return cat_edit(store.merge_category, cid, into)

    @app.post("/api/seed")
    def seed_examples():
        from ..seed import seed
        if store.counts()["total"]:
            raise HTTPException(400, "이미 자료가 있어요")
        return {"added": seed(ingest, clock.now())}

    @app.get("/api/graph")
    def graph_data():
        return graph.export()

    @app.post("/api/settings/graph")
    def graph_settings(shape: str = Form(None), look: str = Form(None), quality: str = Form(None)):
        allowed = {"shape": {"stars", "solar"}, "look": {"rich", "calm"}, "quality": {"high", "normal", "saver"}}
        for k, v in (("shape", shape), ("look", look), ("quality", quality)):
            if v is not None:
                if v not in allowed[k]:
                    raise HTTPException(400, f"{k} 값이 틀려요")
                store.set_setting("graph_" + k, v)
        return {k: store.get_setting("graph_" + k, d) for k, d in GRAPH_DEFAULTS.items()}

    @app.post("/api/settings/text")
    def text_settings(size: str = Form(...)):
        if size not in TEXT_SIZES:
            raise HTTPException(400, "글씨 크기 값이 틀려요")
        store.set_setting("ui_text", size)
        return {"size": size}

    return app
