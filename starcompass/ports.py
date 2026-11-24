"""포트(바깥과 닿는 경계). 어댑터는 adapters/에, 시험용 가짜는 tests/에."""
from __future__ import annotations

from typing import Protocol

from .domain import Enrichment, Extracted


class PageFetcher(Protocol):
    def fetch(self, url: str) -> tuple[str, str]:
        """(content_type, 본문 문자열). 실패하면 FetchError."""


class FetchError(Exception):
    pass


class Enricher(Protocol):
    """분류·요약. 프로토타입은 낱말 규칙(RuleEnricher), 실제 서비스는 Claude(claude -p)."""
    def enrich(self, title: str, text: str) -> Enrichment: ...


class Clock(Protocol):
    def now(self) -> float: ...


class ContentExtractor(Protocol):
    def extract_file(self, path: str, file_name: str) -> Extracted: ...
    def extract_html(self, html: str, url: str) -> Extracted: ...
