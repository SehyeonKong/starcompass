"""뜻으로 찾기(SRS §6.5, FR-S4·S7·S10·S11·S14·S15): 단어 검색 결과를 먼저 보이고, 문장 질문이면 Claude가
검색어를 풀고(parse_query) 후보 최대 50개 중에서 고른(rerank) 순서로 바꿔 끼움. 고르지 않은 후보는 '관련 낮음'으로 접음.
실패·한도·시간 초과면 단어 검색 결과로 끝내고 이유를 보임. 새 검색이 오면 앞 검색의 Claude는 닫음.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime as _dt

from .ports import LLMError, RateLimited
from .services import Search, looks_like_request, normalize

CAND_MAX = 50
CACHE_SEC = 10 * 60
QUESTION_RE = re.compile(r"[?？]|(어디|언제|무엇|뭐|어떤|어떻게|있었|했던|저번|지난|예전|관련|비슷한)")
FORMATS = {"hwp": (".hwp", ".hwpx"), "pdf": (".pdf",), "pptx": (".pptx", ".ppt", ".key"), "xlsx": (".xlsx", ".xls", ".csv", ".numbers"),
           "docx": (".docx", ".doc", ".rtf", ".odt", ".pages"), "사진": (".jpg", ".jpeg", ".png", ".heic", ".gif", ".webp")}

PARSE = """작업: 검색어 풀기
오늘: {today}
대분류: {cats}
<검색어>{q}</검색어>
한 줄 JSON 하나로만 답해요:
{{"keywords": [원래 낱말, 붙여 쓴 말을 나눈 것, 비슷한 말·영어·줄임말을 섞어 8~12개, 각 2~15자], "date_from": "YYYY-MM-DD" 또는 null, "date_to": "YYYY-MM-DD" 또는 null, "formats": ["hwp","pdf","pptx","xlsx","docx","사진"] 중 검색어가 말한 것만, "categories": [위 대분류 중 검색어가 말한 것만]}}
'지난달'·'작년'처럼 기간을 말했을 때만 날짜를 채워요."""

RERANK = """작업: 고르기
<검색어>{q}</검색어>
<후보>
{lines}
</후보>
검색어로 찾으려는 자료와 분명히 관련 있는 후보 번호만, 잘 맞는 순서대로 쉼표로 답해요(예: 3, 0, 7). 억지로 채우지 말아요(보통 1~5개). 하나도 없으면 없음."""


def wants_claude(q: str) -> bool:
    """짧은 단어 검색(2단어 이하, 질문 표현 없음)은 Claude 없이(FR-S3)."""
    q = q.strip()
    return len(q) >= 4 and (len(q.split()) >= 3 or bool(QUESTION_RE.search(q)) or looks_like_request(q))


def parse_json_line(s: str) -> dict:
    a, b = (s or "").find("{"), (s or "").rfind("}")
    if a < 0 or b <= a:
        raise ValueError("JSON 없음")
    d = json.loads(s[a:b + 1])
    if not isinstance(d, dict):
        raise ValueError("JSON 객체 아님")
    return d


def parse_picks(s: str, n: int) -> list[int]:
    """'3, 0, 7' → [3, 0, 7]. 범위 밖·중복은 버림, '없음'이면 []."""
    out = []
    for m in re.findall(r"\d+", s or ""):
        i = int(m)
        if 0 <= i < n and i not in out:
            out.append(i)
    return out


class Superseded(Exception):
    """새 검색이 와서 이 검색은 버림(FR-S14)."""


class SmartSearch:
    def __init__(self, store, search: Search, lane, clock, outbound=None):
        self.store, self.search, self.lane, self.clock = store, search, lane, clock
        self.outbound = outbound          # 비밀값 가리기·비공개 검사(검색 줄도 밖으로 나가는 글)
        self._cache: dict[tuple, tuple[float, dict]] = {}
        self._current = None
        self._lock = threading.Lock()
        self._gen = 0
        self._inflight: dict[tuple, threading.Event] = {}     # 같은 질문이 도는 중이면 기다렸다 같이 씀(검색 결과 + 답 근거)

    def run(self, q: str, view: str = "", filt: dict | None = None) -> dict:
        q = " ".join(q.split())[:300]
        filt = filt or {}
        key = (q, view, tuple(sorted(filt.items())))
        now = self.clock.now()
        hit = self._cache.get(key)
        if hit and now - hit[0] < CACHE_SEC:
            return dict(hit[1], cached=True)
        with self._lock:
            ev = self._inflight.get(key)
            mine = ev is None
            if mine:
                ev = self._inflight[key] = threading.Event()
        if not mine:                          # 같은 질문이 이미 도는 중 → 끝나길 기다려 그 결과를
            ev.wait(30)
            hit = self._cache.get(key)
            if hit:
                return dict(hit[1], cached=True)
            raise Superseded()
        try:
            return self._run_once(q, view, filt, key, now)
        finally:
            with self._lock:
                self._inflight.pop(key, None)
            ev.set()

    def _run_once(self, q: str, view: str, filt: dict, key: tuple, now: float) -> dict:
        word = self.search.run(q, limit=CAND_MAX, view=view, filt=filt)
        if not (self.lane and self.lane.available()):
            return dict(word, mode="word", note="지금은 단어 검색만(Claude 쉬는 중)", low=[], private=[])
        with self._lock:                       # 앞 검색의 Claude는 닫음
            self._gen += 1
            gen = self._gen
            if self._current is not None:
                self._current.close()
            sess = self._current = self.lane.session()
        try:
            out = self._run(q, view, word, sess, gen, filt)
        except RateLimited as e:
            self.lane.rest(e.until)
            return dict(word, mode="word", note="Claude 한도라 단어 검색 결과예요", low=[], private=[])
        except LLMError as e:
            if gen != self._gen:
                raise Superseded() from None
            return dict(word, mode="word", note=f"Claude가 답하지 못해 단어 검색 결과예요({str(e)[:40]})", low=[], private=[])
        finally:
            sess.close()
        if gen != self._gen:
            raise Superseded()
        self._cache[key] = (now, out)
        return out

    def _clean(self, prompt: str) -> str:
        return self.outbound.clean(prompt)[0] if self.outbound else prompt

    def _run(self, q: str, view: str, word: dict, sess, gen: int, filt: dict) -> dict:
        today = _dt.fromtimestamp(self.clock.now())
        cats = ", ".join(c["name"] for c in self.store.tree())
        cond: dict = {}
        try:
            cond = parse_json_line(sess.ask(self._clean(PARSE.format(today=today.strftime("%Y-%m-%d (%a)"), cats=cats, q=q))))
        except (ValueError, TypeError):
            cond = {}
        if gen != self._gen:
            raise Superseded()
        keywords = [k for k in (cond.get("keywords") or []) if isinstance(k, str) and 2 <= len(k.strip()) <= 20][:12]
        # 후보: 원래 검색 결과 먼저, 그다음 풀어진 낱말들로 찾은 것(자료 단위, 겹치면 한 번)
        rows, seen = [], set()
        for r in word["results"]:
            rows.append(r); seen.add(r["item"]["id"])
        for k in keywords:
            for r in self.search.run(k, limit=12, view=view, filt=filt)["results"]:
                if r["item"]["id"] not in seen and len(rows) < CAND_MAX * 2:
                    rows.append(r); seen.add(r["item"]["id"])
        rows = [r for r in rows if keep(r["item"], cond)]
        private = [r for r in rows if r["item"]["private"]]            # 비공개는 Claude 후보에 안 넣음(§6.5-7)
        cands = [r for r in rows if not r["item"]["private"]][:CAND_MAX]
        filters = describe(cond)
        if not cands:
            return dict(q=q, terms=word["terms"], results=[], low=[], private=private, mode="claude", note="", keywords=keywords,
                        filters=filters, related_subs=[])
        lines = "\n".join(f"{i}. {cand_line(r['item'])}" for i, r in enumerate(cands))
        picks = parse_picks(sess.ask(self._clean(RERANK.format(q=q, lines=lines))), len(cands))
        chosen = [cands[i] for i in picks]
        low = [r for i, r in enumerate(cands) if i not in picks]
        return dict(q=q, terms=sorted(set(word["terms"]) | {normalize(k) for k in keywords}), results=chosen, low=low, private=private,
                    mode="claude", note="", keywords=keywords, filters=filters, related_subs=[])


def cand_line(it: dict) -> str:
    """후보 한 줄: 제목 · 분류 · 종류 · 한 줄 요약 · 태그(내용은 짧게, 비밀값은 바깥 겹에서 가림)."""
    bits = [it["title"] or "제목 없음", f'{it["cat_name"]} › {it["sub_name"]}']
    if it.get("item_type"):
        bits.append(it["item_type"])
    if it.get("summary"):
        bits.append(it["summary"][:90])
    if it.get("tags"):
        bits.append(" ".join("#" + t for t in it["tags"][:5]))
    return " · ".join(b.replace("\n", " ") for b in bits)


def keep(it: dict, cond: dict) -> bool:
    """검색 조건으로 거르기: 기간(넣은 날)·파일 형식·대분류(FR-S4·S15)."""
    df, dt = cond.get("date_from"), cond.get("date_to")
    try:
        if df and it["created_at"] < _dt.fromisoformat(df).timestamp():
            return False
        if dt and it["created_at"] >= _dt.fromisoformat(dt).timestamp() + 86400:
            return False
    except (ValueError, TypeError):
        pass
    fmts = [f for f in (cond.get("formats") or []) if f in FORMATS]
    if fmts:
        name = (it.get("file_name") or "").lower()
        if not any(name.endswith(FORMATS[f]) for f in fmts) and not ("사진" in fmts and it["kind"] == "photo"):
            return False
    cats = [c for c in (cond.get("categories") or []) if isinstance(c, str)]
    if cats and it["cat_name"] not in cats:
        return False
    return True


def describe(cond: dict) -> list[str]:
    out = []
    if cond.get("date_from") or cond.get("date_to"):
        out.append(f'{cond.get("date_from") or "…"} ~ {cond.get("date_to") or "…"}')
    out += [f for f in (cond.get("formats") or []) if f in FORMATS]
    out += [c for c in (cond.get("categories") or []) if isinstance(c, str)]
    return out
