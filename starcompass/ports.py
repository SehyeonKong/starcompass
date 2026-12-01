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
    """분류·요약. 실제는 Claude(ClaudeEnricher, claude -p), 시험·대신할 길은 낱말 규칙(RuleEnricher).
    meta = 파일 이름·종류 같은 덧붙임 말. 실패하면 LLMError(RateLimited 포함)."""
    def enrich(self, title: str, text: str, meta: str = "") -> Enrichment: ...


class LLMRunner(Protocol):
    """구조화된 AI 작업 한 번(SRS LLM 포트). 실제는 claude -p --json-schema, 시험은 정해진 JSON(FakeLLM).
    돌려주는 것: {"data": 구조화 결과, "usage": {...}, "sec": 걸린 초}"""
    def run_json(self, system: str, prompt: str, schema: dict, model: str, timeout: float) -> dict: ...


class LLMError(Exception):
    """Claude 호출 실패(형식이 틀림·멈춤·로그인 풀림 등). 다시 해 볼 수 있음."""


class RateLimited(LLMError):
    """사용량 한도. until = 다시 해도 될 때(모르면 None → 큐가 정한 만큼 쉼)."""
    def __init__(self, msg: str, until: float | None = None):
        super().__init__(msg)
        self.until = until


class Clock(Protocol):
    def now(self) -> float: ...


class ContentExtractor(Protocol):
    def extract_file(self, path: str, file_name: str) -> Extracted: ...
    def extract_html(self, html: str, url: str) -> Extracted: ...


class Answerer(Protocol):
    """요청에 답하기. 실제는 구독 claude -p(ClaudeCliAnswerer), 시험은 가짜. on_text로 글을 조금씩 넘긴다."""
    def answer(self, system: str, prompt: str, on_text) -> str: ...


class AnswerError(Exception):
    pass


class Notifier(Protocol):
    """맥 알림 센터 등으로 알림 보내기. 시험은 가짜."""
    def notify(self, title: str, body: str, subtitle: str = "") -> None: ...


class DeviceCalendar(Protocol):
    """맥 캘린더(=iCloud로 맞춰진 아이폰 달력). 실제는 스타컴퍼스 달력 도우미(adapters/mac_calendar), 시험은 가짜.
    status: not_determined·denied·restricted·full·write_only·unavailable"""
    def status(self) -> str: ...
    def request(self) -> str: ...
    def calendars(self) -> list[dict]: ...
    def events(self, start: float, end: float, exclude: list[str]) -> list[dict]: ...
    def ensure_calendar(self, title: str, cal_id: str | None) -> dict: ...
    def apply(self, cal_id: str, ops: list[dict]) -> list[dict]: ...


class CalendarError(Exception):
    pass


class SecretStore(Protocol):
    """비밀값 보관. 실제는 맥 키체인(adapters/keychain.KeychainSecrets), 시험은 DB(SettingsSecrets)."""
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...
