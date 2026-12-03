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

# 12/03 속도: Claude에겐 낱말만 묻고(JSON 120토큰 → 한 줄), 기간·형식·분류는 맥에서(local_cond).
# 기간까지 맡기면 Claude가 속으로 날짜를 셈하느라 출력이 600토큰·3.5초로 늘었고, 말하지 않은 분류를 붙여 결과를 다 거르기도 했음
PARSE = """작업: 검색어 풀기
<검색어>{q}</검색어>
이 검색어로 자료를 찾을 낱말 6~10개를 쉼표로 한 줄에만 답해요(원래 낱말, 붙여 쓴 말을 나눈 것, 비슷한 말·영어·줄임말). 기간 말(지난달·작년 등)은 빼요.
예) 작년 전세 계약서 특약 → 전세, 계약서, 전세계약, 특약, 특약사항, 임대차, lease"""
FORMAT_WORDS = {"hwp": r"한글\s*(파일|문서)|hwp", "pdf": r"pdf", "pptx": r"ppt|파워\s*포인트|피피티|슬라이드|키노트",
                "xlsx": r"엑셀|xlsx|csv|스프레드\s*시트", "docx": r"워드|docx|word", "사진": r"사진|스크린\s*샷|캡처|이미지"}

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


def local_cond(q: str, cat_names: list[str], today) -> dict:
    """기간·형식·대분류는 Claude 없이 검색어 낱말로(FR-S4·S15). 대분류는 이름이 그대로 나올 때만."""
    low = (q or "").lower()
    out = dict(formats=[f for f, pat in FORMAT_WORDS.items() if re.search(pat, low)],
               categories=[c for c in cat_names if c and c in q])
    rng = saved_range(q, today)
    if rng:
        out["date_from"], out["date_to"] = rng
    return out


def parse_cond(s: str, cat_names: list[str]) -> dict:
    """풀기 답 → 조건. 쉼표 한 줄('낱말:'이 붙어도 됨)이나 예전 JSON 둘 다. 형식·분류는 아는 값만(엉뚱한 글이 결과를 다 거르지 않게)."""
    s = (s or "").strip()
    if "{" in s and "}" in s:
        try:
            d = parse_json_line(s)
        except ValueError:
            d = {}
    else:
        line = next((ln for ln in s.splitlines() if ln.strip()), "")
        line = re.sub(r"^\s*(낱말|검색어|키워드)\s*[:：]\s*", "", line)
        d = {"keywords": [v.strip(" '\"`.") for v in re.split(r"[,，、]", line) if v.strip(" '\"`.")]}
    out = dict(keywords=[k for k in (d.get("keywords") or []) if isinstance(k, str)],
               formats=[f for f in (d.get("formats") or []) if f in FORMATS],
               categories=[c for c in (d.get("categories") or []) if c in cat_names])
    for k in ("date_from", "date_to"):
        if isinstance(d.get(k), str):
            out[k] = d[k]
    return out


SEASONS = {"봄": (3, 5), "여름": (6, 8), "가을": (9, 11)}


def saved_range(q: str, today) -> tuple[str, str] | None:
    """넣은 날 기간 말(과거) → ('YYYY-MM-DD', 'YYYY-MM-DD'). 오늘·어제·그저께·이번/지난 주·이번/지난달·올해·작년·재작년,
    (올해·작년) n월, (올해·작년) 봄·여름·가을·겨울, 최근·지난 n일/주/달. 없으면 None('지난번'·'예전'처럼 흐린 말은 기간 아님)."""
    from datetime import date, timedelta as td
    t = q or ""
    iso = lambda a, b: (a.isoformat(), b.isoformat())  # noqa: E731

    def month_end(y: int, m: int) -> date:
        return (date(y + m // 12, m % 12 + 1, 1) - td(days=1))
    m = re.search(r"(?:최근|지난)\s*(\d{1,3})\s*(일|주|주일|달|개월|년)", t)
    if m:
        n = int(m.group(1)); days = n * {"일": 1, "주": 7, "주일": 7, "달": 30, "개월": 30, "년": 365}[m.group(2)]
        return iso(today - td(days=days - 1), today)
    year = today.year - 2 if "재작년" in t else today.year - 1 if re.search(r"작년|지난\s*해|지난해", t) else None
    m = re.search(r"(20\d\d)\s*년", t)
    if m and 2000 <= int(m.group(1)) <= today.year:
        year = int(m.group(1))
    m = re.search(r"(\d{1,2})\s*월", t)
    if m and 1 <= int(m.group(1)) <= 12:
        mo = int(m.group(1)); y = year or (today.year if mo <= today.month else today.year - 1)
        return iso(date(y, mo, 1), month_end(y, mo))
    for name, (a, b) in SEASONS.items():
        if name in t:
            y = year or (today.year if today.month > b or (today.month >= a) else today.year - 1)
            return iso(date(y, a, 1), min(month_end(y, b), today) if y == today.year else month_end(y, b))
    if "겨울" in t:
        y = year if year is not None else (today.year if today.month >= 12 else today.year - 1)   # y년 12월 ~ 다음 해 2월
        return iso(date(y, 12, 1), min(month_end(y + 1, 2), today))
    if year is not None:
        return iso(date(year, 1, 1), date(year, 12, 31))
    if re.search(r"올해|금년", t):
        return iso(date(today.year, 1, 1), today)
    if re.search(r"(지난|저번)\s*달", t):
        a = (today.replace(day=1) - td(days=1)).replace(day=1)
        return iso(a, month_end(a.year, a.month))
    if re.search(r"이번\s*달", t):
        return iso(today.replace(day=1), today)
    mon = today - td(days=today.weekday())
    if re.search(r"(지난|저번)\s*주", t):
        return iso(mon - td(days=7), mon - td(days=1))
    if re.search(r"이번\s*주", t):
        return iso(mon, today)
    if "그저께" in t or "그제" in t:
        d = today - td(days=2); return iso(d, d)
    if "어제" in t:
        d = today - td(days=1); return iso(d, d)
    if "오늘" in t:
        return iso(today, today)
    return None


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
        today = _dt.fromtimestamp(self.clock.now()).date()
        names = [c["name"] for c in self.store.tree()]
        cond = parse_cond(sess.ask(self._clean(PARSE.format(q=q))), names)
        for k, v in local_cond(q, names, today).items():  # 맥에서 정한 조건이 앞섬(예전 JSON 답의 값은 맥이 못 찾을 때만)
            if v:
                cond[k] = v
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
