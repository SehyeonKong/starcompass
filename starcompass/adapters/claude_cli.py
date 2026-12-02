"""구독 Claude(claude -p)로 답하기. 도구는 하나도 주지 않는다(읽고 답만) — 자료 속 글이 무언가를 시킬 수 없게."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading

from ..ports import AnswerError


class ClaudeCliAnswerer:
    def __init__(self, workdir: str, binary: str | None = None, timeout: float = 240, model: str | None = None):
        self.workdir = workdir
        os.makedirs(workdir, exist_ok=True)   # 빈 폴더에서 실행 → 다른 프로젝트 설정·메모를 끌어오지 않음
        self.binary = binary or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
        self.timeout = timeout
        self.model = model or os.environ.get("STARCOMPASS_CLAUDE_MODEL") or None

    def command(self, system: str) -> list[str]:
        cmd = [self.binary, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
               "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--setting-sources", "",
               "--system-prompt", system]
        return cmd + (["--model", self.model] if self.model else [])

    def answer(self, system: str, prompt: str, on_text) -> str:
        if not os.path.exists(self.binary):
            raise AnswerError("claude 명령을 찾지 못했어요")
        # API 키가 있으면 종량 과금으로 빠지므로 빼고 → 로그인한 구독으로만
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        with tempfile.TemporaryFile("w+", encoding="utf-8") as err_f:
            p = subprocess.Popen(self.command(system), cwd=self.workdir, env=env, stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=err_f, text=True, encoding="utf-8")
            timer = threading.Timer(self.timeout, p.kill)
            timer.start()
            parts, final, err = [], None, None
            try:
                p.stdin.write(prompt)
                p.stdin.close()
                for line in p.stdout:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    t = d.get("type")
                    if t == "stream_event":
                        ev = d.get("event") or {}
                        delta = ev.get("delta") or {}
                        if ev.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
                            parts.append(delta.get("text", ""))
                            on_text(delta.get("text", ""))
                    elif t == "result":
                        if d.get("is_error") or d.get("subtype") != "success":
                            err = str(d.get("result") or d.get("subtype") or "실패")
                        else:
                            final = d.get("result")
                p.wait()
            finally:
                timer.cancel()
            if err:
                raise AnswerError(err[:300])
            if p.returncode != 0 and not parts:
                err_f.seek(0)
                raise AnswerError((err_f.read().strip() or f"claude가 멈췄어요({p.returncode})")[:300])
        return final if final is not None else "".join(parts)


# ---------- 구조화된 작업(정리 등): claude -p --json-schema (SRS §6.2, AI-1·2·3·4·10) ----------
LIMIT_WORDS = ("usage limit", "rate limit", "rate_limit", "limit reached", "429", "overloaded", "too many requests",
               "hit your", "5-hour limit", "weekly limit", "usage credits")
# 2026-12-02 실제 문구(SP-1): "You've hit your 5-hour limit · resets 1:10am (Asia/Seoul) · out of usage credits"
RESET_RE = __import__("re").compile(r"(?i)resets\s+(?:([A-Z][a-z]{2})\s+(\d{1,2}),?\s+(?:at\s+)?)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)")
MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def reset_time(msg: str, now: float) -> float | None:
    """'resets 1:10am' · 'resets Dec 3, 5pm' → 그 시각(맥의 현지 시간, 지났으면 다음 날)."""
    from datetime import datetime, timedelta
    m = RESET_RE.search(msg or "")
    if not m:
        return None
    mon, day, hh, mm, ap = m.groups()
    h = int(hh) % 12 + (12 if ap.lower() == "pm" else 0)
    base = datetime.fromtimestamp(now)
    t = base.replace(hour=h, minute=int(mm or 0), second=0, microsecond=0)
    if mon and mon.lower() in MONTHS:
        t = t.replace(month=MONTHS[mon.lower()], day=int(day))
        if t.timestamp() < now - 86400:
            t = t.replace(year=t.year + 1)
    elif t.timestamp() <= now:
        t += timedelta(days=1)
    return t.timestamp()


class ClaudeJsonRunner:
    """LLMRunner 실제판. 도구 없음·빈 폴더·API 키 뺀 환경·설정 안 읽음. structured_output만 씀(없으면 실패)."""

    def __init__(self, workdir: str, binary: str | None = None):
        self.workdir = workdir
        os.makedirs(workdir, exist_ok=True)
        self.binary = binary or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")

    def command(self, system: str, schema: dict, model: str) -> list[str]:
        return [self.binary, "-p", "--model", model, "--output-format", "json", "--tools", "", "--strict-mcp-config",
                "--setting-sources", "", "--no-session-persistence", "--disable-slash-commands", "--system-prompt", system,
                "--json-schema", json.dumps(schema, ensure_ascii=False)]

    @staticmethod
    def env() -> dict:
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        env.update(CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", DISABLE_AUTOUPDATER="1")   # 시작 2초 → 0.5초(AI-10)
        return env

    def run_json(self, system: str, prompt: str, schema: dict, model: str = "haiku", timeout: float = 120) -> dict:
        import time
        from ..ports import LLMError
        if not os.path.exists(self.binary):
            raise LLMError("claude 명령을 찾지 못했어요")
        t = time.time()
        try:
            p = subprocess.run(self.command(system, schema, model), input=prompt, capture_output=True, text=True, encoding="utf-8",
                               cwd=self.workdir, env=self.env(), timeout=timeout)
        except subprocess.TimeoutExpired:
            raise LLMError(f"{int(timeout)}초 안에 끝나지 않았어요") from None
        return parse_json_result(p.stdout, p.stderr, p.returncode, round(time.time() - t, 2))


def parse_json_result(stdout: str, stderr: str, code: int, sec: float, now: float | None = None) -> dict:
    """claude -p --output-format json 결과 읽기. 한도로 보이면 RateLimited, 그 밖의 실패는 LLMError."""
    import re
    import time
    from ..ports import LLMError, RateLimited
    try:
        d = json.loads(stdout)
    except ValueError:
        d = None
    msg = (str(d.get("result") or d.get("subtype") or "") if isinstance(d, dict) else "") or (stderr or stdout or "").strip()
    if not isinstance(d, dict) or d.get("is_error") or d.get("subtype") not in (None, "success"):
        low = msg.lower()
        if any(w in low for w in LIMIT_WORDS):
            now = now or time.time()
            m = re.search(r"\|(\d{10})\b", msg)          # 'limit reached|1764000000' 모양이면 그때까지
            until = float(m.group(1)) if m and float(m.group(1)) > now else reset_time(msg, now)
            raise RateLimited(msg[:200], until)
        raise LLMError((msg or f"claude가 멈췄어요({code})")[:300])
    if d.get("structured_output") is None:
        raise LLMError("정리 결과(structured_output)가 없어요: " + str(d.get("result"))[:200])
    u = d.get("usage") or {}
    return dict(data=d["structured_output"], sec=sec, turns=d.get("num_turns"), cost=d.get("total_cost_usd"),
                usage=dict(input=u.get("input_tokens"), output=u.get("output_tokens"), cache_create=u.get("cache_creation_input_tokens"),
                           cache_read=u.get("cache_read_input_tokens")))
