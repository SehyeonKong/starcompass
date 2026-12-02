"""Claude 정리(Enricher 포트의 실제판): 요약·태그·분류·찾을 말·종류·날짜·오래된 정보를 한 번에 (SRS §6.2 enrich).

규격(지시·모양·검사)은 enrich_spec, 실행은 LLMRunner(claude -p --json-schema). 형식이 틀리면 1번만 다시 묻고, 그래도 틀리면 실패.
"""
from __future__ import annotations

from typing import Callable

from ..domain import FALLBACK, Enrichment
from ..enrich_spec import SCHEMA, SYSTEM, EnrichFormatError, Spec, prompt, validate
from ..ports import LLMError, LLMRunner


class ClaudeEnricher:
    def __init__(self, runner: LLMRunner, spec: Callable[[], Spec], model: str = "haiku", timeout: float = 120,
                 today: Callable[[], str] = lambda: "", on_call: Callable[[dict], None] | None = None):
        self.runner, self.spec, self.model, self.timeout, self.today = runner, spec, model, timeout, today
        self.on_call = on_call          # 호출 기록(ai_calls·예산)

    def enrich(self, title: str, text: str, meta: str = "") -> Enrichment:
        spec = self.spec()
        p, sent = prompt(spec, title, text, meta, self.today())
        last = None
        for attempt in range(2):        # 형식이 틀리면 한 번만 다시
            out = self.runner.run_json(SYSTEM, p, SCHEMA, self.model, self.timeout)
            if self.on_call:
                self.on_call(dict(task="enrich", model=self.model, attempt=attempt, **{k: out.get(k) for k in ("sec", "usage", "cost")}))
            try:
                v = validate(out["data"], spec, FALLBACK)
                break
            except EnrichFormatError as e:
                last = e
        else:
            raise LLMError(f"정리 결과 형식이 틀렸어요: {last}")
        return Enrichment(v["category"], v["sub"], v["confidence"], v["summary"], v["tags"], model=f"claude-{self.model}",
                          summary_long=v["summary_long"], search_phrases=v["search_phrases"], item_type=v["item_type"], lang=v["lang"],
                          stale=v["stale"], has_code=v["has_code"], alternatives=v["alternatives"], new_sub=v["new_sub"],
                          review=v["review"], dates=v["dates"], input_chars=sent)
