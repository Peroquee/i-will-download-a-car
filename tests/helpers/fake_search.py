"""Fake search sources for the tests of the search service and its API (#87, #88).

`fake_registry()` builds a registry of in-memory adapters: each answers `search()` from a list,
can be told to sleep, to fail, or to be off by default, and remembers what it was asked. Nothing
here touches the network.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from ytp.search import AdapterContext, RegisteredSource
from ytp.search.base import DownloadPlan, SearchList, SearchResult, SourceError, SourceSpec


def spec_for(name: str, **overrides) -> SourceSpec:
    values = {
        "name": name,
        "label": name.replace("_", " ").title(),
        "homepage": f"https://{name}.example/",
        "api_docs": f"https://{name}.example/api",
        "legal_basis": "a test source: everything here is made up",
        "terms_url": f"https://{name}.example/terms",
        "rate_limit_per_second": 100.0,
        "user_agent": "youtube-premium tests",
        "allowed_hosts": (f"{name}.example", "cdn.example"),
        "kinds": ("direct",),
        "default_target": "movies",
    }
    values.update(overrides)
    return SourceSpec(**values)


def result(source: str, item_id: str, title: str | None = None, **overrides) -> SearchResult:
    values = {
        "source": source,
        "item_id": item_id,
        "title": title or f"{source} {item_id}",
        "page_url": f"https://{source}.example/details/{item_id}",
        "kind": "direct",
        "suggested_target": "movies",
    }
    values.update(overrides)
    return SearchResult(**values)


@dataclass
class FakeAdapter:
    spec: SourceSpec
    results: list[SearchResult] = field(default_factory=list)
    delay: float = 0.0  # seconds search() sleeps (in small steps, so it can stop at the deadline)
    error: Exception | None = None  # raised by search() instead of answering
    honour_deadline: bool = True
    total: object = None  # what the source says the whole query has (#104); None = it does not say
    plans: dict[str, DownloadPlan] = field(default_factory=dict)
    queries: list[str] = field(default_factory=list)
    offsets: list[int] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    calls: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        with self.lock:
            self.calls += 1
            self.queries.append(query)
            self.offsets.append(offset)
        if self.delay:
            end = time.monotonic() + self.delay
            while time.monotonic() < end:
                if self.honour_deadline and time.monotonic() > deadline:
                    raise SourceError(f"{self.spec.label} took too long")
                time.sleep(0.01)
        if self.error is not None:
            raise self.error
        # One page of the list, like a source with real paging; `more` tells a next page exists.
        page = SearchList(list(self.results)[offset : offset + limit])
        page.more = offset + limit < len(self.results)
        page.total = self.total
        return page

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        self.resolved.append(item_id)
        try:
            return self.plans[item_id]
        except KeyError:
            raise SourceError(f"{self.spec.label} does not know {item_id!r}") from None


def fake_registry(*adapters: FakeAdapter) -> tuple[RegisteredSource, ...]:
    """A registry whose factories hand out exactly these adapter objects."""
    return tuple(
        RegisteredSource(spec=adapter.spec, factory=(lambda ctx, a=adapter: a))
        for adapter in adapters
    )


def context() -> AdapterContext:
    return AdapterContext(settings=None, fetcher=None)


MEDIATHEK_QUERY = "mediathek"


class FakeMediathek(FakeAdapter):
    """A stand-in for MediathekView (#101): three episodes of one series, none of them numbered,
    listed newest first as the real API does. It answers only the query "mediathek" (and nothing
    for any other), so the other search tests keep their three hits; a download plan exists for
    each, and nothing is fetched (the test apps do not run the direct worker)."""

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        if MEDIATHEK_QUERY not in query.lower():
            return SearchList(more=False)
        return super().search(query, limit, deadline, offset)


def mediathek_adapter() -> FakeMediathek:
    episodes = (("e3", "Das Finale", 300), ("e2", "Die Mitte", 200), ("e1", "Der Anfang", 100))
    adapter = FakeMediathek(
        spec_for(
            "mediathek",
            label="Mediathek",
            kinds=("direct",),
            allowed_hosts=("mediathek.example",),
            default_target="series",
        ),
        results=[
            result(
                "mediathek",
                item_id,
                title=title,
                page_url="",
                licence="Frei angebotene Sendung",
                kind="direct",
                suggested_target="series",
                suggested_metadata={"title": "Die Serie"},
                published=published,
            )
            for item_id, title, published in episodes
        ],
    )
    adapter.plans = {
        item_id: DownloadPlan(
            "direct", f"https://mediathek.example/{item_id}.mp4", title, extension_hint="mp4"
        )
        for item_id, title, _ in episodes
    }
    return adapter


MANY_QUERY = "viele"
MANY_HITS = 120


class FakeMany(FakeAdapter):
    """A source with 120 hits (#102): the page loads 50, then "load all" gets the rest. It answers
    only the query "viele", so the other search tests keep their three hits."""

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        if MANY_QUERY not in query.lower():
            return SearchList(more=False)
        return super().search(query, limit, deadline, offset)


def many_adapter() -> FakeMany:
    return FakeMany(
        spec_for("many", label="Many", kinds=("direct",), allowed_hosts=("many.example",)),
        total=MANY_HITS,
        results=[
            result(
                "many",
                f"m{number:03d}",
                title=f"Folge {number}",
                page_url="",
                kind="direct",
                suggested_target="movies",
                suggested_metadata={"title": f"Folge {number}", "year": 2020},
            )
            for number in range(1, MANY_HITS + 1)
        ],
    )
