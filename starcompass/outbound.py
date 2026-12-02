"""밖으로 나가는 글은 한 곳에서 거른다(SRS §3.1, AI-18·FR-P20, FR-G13).

- 비밀값 가리기: API 키·토큰·비밀번호처럼 보이는 부분을 `[가린 비밀값]`으로. 원문은 맥에 그대로.
- 비공개 자료 두 번째 겹: 보내려는 글에 비공개 자료의 제목·본문 조각이 들어 있으면 아예 보내지 않음
  (첫 겹은 검색·브리핑·정리에서 비공개 자료를 빼는 것. 이건 그게 새더라도 막는 마지막 문).
Claude로 가는 두 어댑터(답하기·정리)를 GuardedAnswerer·GuardedRunner로 감싸 모든 호출이 여길 지남.
"""
from __future__ import annotations

import re
import threading
import time

from .ports import AnswerError, LLMError

MASK = "[가린 비밀값]"
_KEY_PATTERNS = [
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    r"\bsk-ant-[A-Za-z0-9_\-]{20,}",
    r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_\-]{20,}",
    r"\bgh[pousr]_[A-Za-z0-9]{30,}",
    r"\bgithub_pat_[A-Za-z0-9_]{22,}",
    r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",
    r"\bAIza[0-9A-Za-z_\-]{30,}",
    r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}",
    r"\b(?:glpat|hf|npm|pypi)[-_][A-Za-z0-9_\-]{20,}",
]
KEY_RE = re.compile("|".join(f"(?:{p})" for p in _KEY_PATTERNS))
# 이름표 뒤의 값만 가림: password=…, token: …, 비밀번호: …
LABEL_RE = re.compile(r"(?i)(\b(?:password|passwd|pwd|passcode|token|secret|api[_\- ]?key|access[_\- ]?key|client[_\- ]?secret)\b|비밀번호|비번|암호|패스워드|토큰|(?:api|API|에이피아이) ?키|접속 ?키)"
                      r"(\s*[:=：]\s*|\s+is\s+)([\"']?)([^\s\"',;]{4,})\3")


def mask(text: str) -> tuple[str, int]:
    """(가린 글, 가린 곳 수)."""
    if not text:
        return text, 0
    n = 0

    def key(m):
        nonlocal n
        n += 1
        return MASK

    out = KEY_RE.sub(key, text)

    def label(m):
        nonlocal n
        if m.group(4) == MASK or m.group(4).startswith("[가린"):
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{MASK}{m.group(3)}"

    out = LABEL_RE.sub(label, out)
    return out, n


class Outbound:
    """비밀값 가리기 + 비공개 자료 검사. store가 없으면(시험) 가리기만."""
    CACHE_SEC = 5

    def __init__(self, store=None):
        self.store = store
        self._marks: list[str] = []
        self._at = 0.0
        self._lock = threading.Lock()

    def private_marks(self) -> list[str]:
        """비공개 자료의 알아볼 수 있는 조각: 6자 이상 제목, 본문 앞 24자(20자 이상일 때)."""
        if not self.store:
            return []
        with self._lock:
            if time.time() - self._at < self.CACHE_SEC:
                return self._marks
            marks = []
            with self.store.conn() as db:
                for r in db.execute("""SELECT COALESCE(NULLIF(c.title, ''), '') t, substr(COALESCE(c.text, ''), 1, 200) b
                                       FROM items i LEFT JOIN contents c ON c.item_id = i.id WHERE i.private = 1"""):
                    t = " ".join((r["t"] or "").split())
                    b = " ".join((r["b"] or "").split())[:24]
                    if len(t) >= 6:
                        marks.append(t)
                    if len(b) >= 20:
                        marks.append(b)
            self._marks, self._at = marks, time.time()
            return marks

    def clean(self, *texts: str) -> list[str]:
        out = []
        for t in texts:
            flat = " ".join((t or "").split())
            if any(m in flat for m in self.private_marks()):
                raise PrivateLeak("비공개 자료가 섞여 있어 Claude에게 보내지 않았어요")
            out.append(mask(t)[0])
        return out


class PrivateLeak(LLMError):
    pass


class GuardedRunner:
    """LLMRunner 감싸기(정리 등 구조화 작업)."""
    def __init__(self, inner, outbound: Outbound):
        self.inner, self.outbound = inner, outbound

    def run_json(self, system, prompt, schema, model, timeout):
        (prompt,) = self.outbound.clean(prompt)
        return self.inner.run_json(system, prompt, schema, model, timeout)


class GuardedAnswerer:
    """Answerer 감싸기(묻기·브리핑·비서 창·준비 계획). on_call이 있으면 호출을 기록(AI-9, 사용량 화면)."""
    def __init__(self, inner, outbound: Outbound, on_call=None):
        self.inner, self.outbound, self.on_call = inner, outbound, on_call

    def answer(self, system, prompt, on_text):
        try:
            (prompt,) = self.outbound.clean(prompt)
        except PrivateLeak as e:
            raise AnswerError(str(e)) from None
        t, ok = time.time(), True
        try:
            return self.inner.answer(system, prompt, on_text)
        except Exception:
            ok = False
            raise
        finally:
            if self.on_call:
                try:
                    self.on_call(dict(sec=round(time.time() - t, 2), ok=ok))
                except Exception:
                    pass

    def __getattr__(self, name):          # workdir 등 안쪽 속성은 그대로
        return getattr(self.inner, name)
