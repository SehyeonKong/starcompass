"""흉내 분류기: 낱말 규칙으로 대분류·소분류·요약·태그를 붙인다 (구독 사용량 0).

실제 서비스에선 같은 Enricher 포트에 Claude 어댑터를 끼운다.
"""
from __future__ import annotations

import re
import unicodedata

from ..domain import DEFAULT_TREE, FALLBACK, CategorySeed, Enrichment


def normalize(s: str) -> str:
    return unicodedata.normalize("NFC", s or "").lower()


def _matcher(keyword: str):
    k = normalize(keyword)
    if k.isascii():
        # 영어 낱말은 단어 경계로 (ai·db가 다른 낱말 속에서 잡히지 않게)
        pat = re.compile(r"(?<![a-z0-9])" + re.escape(k) + r"(?![a-z0-9])")
        return lambda text: len(pat.findall(text))
    return lambda text: text.count(k)


class RuleEnricher:
    TITLE_WEIGHT = 2
    LOW_CONFIDENCE = 0.5

    def __init__(self, tree: tuple[CategorySeed, ...] = DEFAULT_TREE):
        self.rules = [(c.name, s.name, [(kw, _matcher(kw)) for kw in s.keywords]) for c in tree for s in c.subs]
        self.user = set()   # 사용자가 만든 분류: 이름을 직접 고른 거라 더 강한 신호

    def add_rule(self, cat: str, sub: str) -> None:
        """사용자가 만든 분류: 이름을 낱말로 씀('모음'이면 대분류 이름)."""
        key = cat if sub == "모음" else sub
        if any(c == cat and s == sub for c, s, _ in self.rules):
            return
        self.rules.append((cat, sub, [(key, _matcher(key))]))
        self.user.add((cat, sub))

    def remove_rules(self, pairs) -> None:
        """지운 분류의 규칙을 뺌(남겨 두면 그 분류 낱말이 점수를 가져가 '기타'로 떨어짐)."""
        gone = set(pairs)
        self.rules = [r for r in self.rules if (r[0], r[1]) not in gone]
        self.user -= gone

    def restore_rules(self, pairs, user_pairs=()) -> None:
        """분류 지우기를 되돌릴 때: 기본 분류는 원래 낱말 규칙으로, 사용자가 만든 분류는 이름 규칙으로 다시 넣음."""
        seeds = {(c.name, s.name): s for c in DEFAULT_TREE for s in c.subs}
        for pair in pairs:
            pair = tuple(pair)
            if pair in seeds and pair not in set(map(tuple, user_pairs)):
                if not any((c, s) == pair for c, s, _ in self.rules):
                    self.rules.append((*pair, [(kw, _matcher(kw)) for kw in seeds[pair].keywords]))
            else:
                self.add_rule(*pair)

    def sync_rules(self, pairs, user_pairs=()) -> None:
        """지금 있는 분류에 맞춰 규칙을 다시 만듦: 기본 분류는 원래 낱말 규칙, 사용자가 만든 분류는 이름 규칙."""
        have, mine = {tuple(p) for p in pairs}, {tuple(p) for p in user_pairs}
        seeds = {(c.name, s.name): s for c in DEFAULT_TREE for s in c.subs}
        self.rules = [(c, s, [(kw, _matcher(kw)) for kw in seeds[(c, s)].keywords]) for c, s in seeds if (c, s) in have and (c, s) not in mine]
        self.user = set()
        for p in pairs:
            if tuple(p) in mine or tuple(p) not in seeds:   # 사용자가 만들었거나 이름을 바꾼 분류: 이름을 낱말로
                self.add_rule(*p)

    def keep_only(self, pairs) -> None:
        """켤 때: 지금 있는 분류의 규칙만 남김(기본 분류를 지웠으면 그 규칙도 빠짐)."""
        have = set(pairs)
        self.rules = [r for r in self.rules if (r[0], r[1]) in have]

    def enrich(self, title: str, text: str, meta: str = "") -> Enrichment:
        t, b = normalize(title), normalize(text)
        scored = []
        for cat, sub, kws in self.rules:
            score, hits = 0, []
            for kw, count in kws:
                n = count(t) * self.TITLE_WEIGHT + count(b)
                if n:
                    score += n
                    hits.append((n, kw))
            if (cat, sub) in self.user:
                score *= 2
            scored.append((score, cat, sub, hits))
        scored.sort(key=lambda x: -x[0])
        best = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0
        if best[0] == 0:
            return Enrichment(FALLBACK[0], FALLBACK[1], 0.0, summarize(text, title), [])
        conf = round(best[0] / (best[0] + second + 1), 2)
        tags = [kw for _, kw in sorted(best[3], key=lambda h: -h[0])][:4]
        return Enrichment(best[1], best[2], conf, summarize(text, title), tags)


_SENT = re.compile(r"(?<=[.!?。])\s+|(?<=다\.)\s*|\n+")


def summarize(text: str, title: str = "", limit: int = 140) -> str:
    """흉내 요약: 앞 문장 몇 개를 잘라 씀. 제목과 똑같은 문장은 건너뜀."""
    lines = [" ".join(l.split()) for l in (text or "").splitlines() if l.strip()]
    if lines and lines[0] == " ".join((title or "").split()).rstrip("…"):
        lines = lines[1:]                      # 첫 줄이 제목이면 건너뜀
    body = " ".join(lines)
    if not body:
        return ""
    out = ""
    for sent in _SENT.split(body):
        sent = sent.strip()
        if not sent or sent == title.strip():
            continue
        if len(out) + len(sent) + 1 > limit:
            if not out:
                out = sent[: limit - 1] + "…"
            break
        out = (out + " " + sent).strip()
    return out
