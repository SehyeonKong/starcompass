import os
import pytest

from starcompass.adapters.extractors import BasicExtractor
from starcompass.adapters.rule_enricher import RuleEnricher
from starcompass.ports import FetchError
from starcompass.services import Graph, Ingest, Search
from starcompass.store import Store


class FakeClock:
    def __init__(self, t=1_764_000_000.0):
        self.t = t

    def now(self):
        return self.t


class FakeFetcher:
    def __init__(self, pages=None):
        self.pages = pages or {}

    def fetch(self, url):
        if url not in self.pages:
            raise FetchError("페이지를 받지 못함: 시험")
        return "text/html; charset=utf-8", self.pages[url]


@pytest.fixture
def env(tmp_path):
    store = Store(str(tmp_path / "t.db"))
    clock = FakeClock()
    fetcher = FakeFetcher()
    ing = Ingest(store, fetcher, BasicExtractor(), RuleEnricher(), clock, str(tmp_path / "files"))
    return dict(store=store, clock=clock, fetcher=fetcher, ingest=ing, search=Search(store), graph=Graph(store, clock), tmp=tmp_path)
