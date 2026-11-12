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
from ytp.search.base import DownloadPlan, SearchResult, SourceError, SourceSpec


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
    plans: dict[str, DownloadPlan] = field(default_factory=dict)
    queries: list[str] = field(default_factory=list)
    resolved: list[str] = field(default_factory=list)
    calls: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def search(self, query: str, limit: int, deadline: float) -> list[SearchResult]:
        with self.lock:
            self.calls += 1
            self.queries.append(query)
        if self.delay:
            end = time.monotonic() + self.delay
            while time.monotonic() < end:
                if self.honour_deadline and time.monotonic() > deadline:
                    raise SourceError(f"{self.spec.label} took too long")
                time.sleep(0.01)
        if self.error is not None:
            raise self.error
        return list(self.results)[:limit]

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
