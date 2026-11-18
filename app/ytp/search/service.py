"""The search itself (issue #87): one query, every switched-on source, one answer.

The service fans a query out to the enabled adapters, each in a worker thread with its own
deadline (`source_timeout`, 15 s by default). A source that is slow, down or refusing us becomes
a warning next to the results of the others; nothing is lost because one source had a bad day.

Fairness towards the sources (#86):

* a token bucket per source (`SourceSpec.rate_limit_per_second`, `burst`): a request waits for
  a token until the source's deadline, then gives up with a warning;
* a cache of the last 200 (source, query) answers for 10 minutes, keyed by a hash, so the same
  question is not asked twice while someone refines their search;
* paging (#102): a source answers `PAGE_SIZE` (50) hits per request and the page can ask for
  page 2, 3, ... up to `MAX_HITS` (500) hits of one source and search (`MAX_PAGES`); a source
  may lower that (`SourceSpec.max_hits`, YouTube 100). Every page is its own request through the
  same token bucket, so "load all" is paced by the source's rate limit and nothing else;
* the thumbnail address of every hit that has one is remembered for an hour (`ThumbIndex`, #135):
  `/api/search/thumb` takes the address from there and never from the browser;
* one search in flight per account: a second one answers 429 (`SearchBusy`). A download's
  `resolve()` takes the same source token and allows at most `MAX_RESOLVING_PER_ACCOUNT` calls
  in flight per account, so the search page cannot bypass the source limits (#90 review).

Privacy: the query is never logged. The log line of a search has the sources asked, the length of
the query and a `query_tag`: 8 hex characters of an HMAC-SHA256 of the query under a random key
made when the service starts (never stored or logged). Within one run the same search carries the
same tag, so repeats are visible; without the key nobody can reverse a tag, not even for a common
title with a dictionary. tests/unit/test_search_service.py proves it.

Which sources are on: `SEARCH_SOURCES` (.env) names the ones switched on at start, empty = every
source whose spec says `enabled_by_default` (YouTube says no). An admin's switch
(`PATCH /api/settings/search`) is kept in `app_state` under `search.<name>.enabled` and wins over
the .env value; it survives a restart.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .. import db as dbmod
from ..state_keys import SEARCH_SOURCE_ENABLED as STATE_KEY
from . import AdapterContext, RegisteredSource
from .base import SearchList, SearchResult, SourceAdapter, SourceError, validate_query

logger = logging.getLogger(__name__)

SOURCE_TIMEOUT = 15.0
CACHE_SECONDS = 600.0
CACHE_ENTRIES = 200
PAGE_SIZE = 50
MAX_HITS = 500  # per source and search; the page stops "load all" here
MAX_PAGES = MAX_HITS // PAGE_SIZE
DEFAULT_LIMIT = PAGE_SIZE
MAX_TITLE = 300

# One account may have this many `resolve()` calls in flight (a download request). The search
# itself stays at one. The cap keeps a single account from occupying the shared thread pool.
MAX_RESOLVING_PER_ACCOUNT = 2


class UnknownSource(ValueError):
    """A source name that is not in the registry."""


class InvalidPage(ValueError):
    """A page number outside 1..MAX_PAGES, or for a source that is not asked."""


class SearchBusy(Exception):
    """This account already has a search or too many downloads being prepared."""


class NoSourceEnabled(Exception):
    """Nothing to ask: every requested source is switched off (or none is registered)."""


class StateUnavailable(Exception):
    """The database is not available, so a switch cannot be stored."""


class TokenBucket:
    """`rate` tokens per second, at most `burst` saved up. `acquire(deadline)` takes one token,
    waiting (with `sleep`) for the next one until the monotonic `deadline`; False = gave up."""

    def __init__(
        self,
        rate: float,
        burst: int,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._rate = rate
        self._burst = max(1, burst)
        self._tokens = float(self._burst)
        self._clock = clock
        self._sleep = sleep
        self._last = clock()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self._clock()
        self._tokens = min(self._burst, self._tokens + (now - self._last) * self._rate)
        self._last = now

    def acquire(self, deadline: float) -> bool:
        while True:
            with self._lock:
                self._refill()
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    return True
                wait = (1.0 - self._tokens) / self._rate
            if self._clock() + wait > deadline:
                return False
            self._sleep(wait)


def _clean_total(value: object) -> int | None:
    """What an adapter reported as the number of hits of the whole query: a whole number of at
    least zero, else None (a bad value from a source is not shown)."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


class ResultCache:
    """The last `entries` answers for `seconds`, least recently used first out."""

    def __init__(
        self, entries: int = CACHE_ENTRIES, seconds: float = CACHE_SECONDS, *, clock=time.monotonic
    ):
        self._entries = entries
        self._seconds = seconds
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, SearchList]] = OrderedDict()
        self._lock = threading.Lock()

    @staticmethod
    def key(source: str, query: str, limit: int, offset: int = 0) -> str:
        raw = f"{source}\0{query.casefold()}\0{limit}\0{offset}".encode()
        return hashlib.sha256(raw).hexdigest()

    def get(self, key: str) -> list[SearchResult] | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, results = item
            if self._clock() >= expires:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return SearchList(results, more=results.more, total=results.total)

    def put(self, key: str, results: list[SearchResult]) -> None:
        with self._lock:
            more = getattr(results, "more", None)
            total = getattr(results, "total", None)
            self._items[key] = (
                self._clock() + self._seconds,
                SearchList(results, more=more, total=total),
            )
            self._items.move_to_end(key)
            while len(self._items) > self._entries:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)


THUMB_INDEX_ENTRIES = 5000
THUMB_INDEX_SECONDS = 3600.0


class ThumbIndex:
    """(source, item id) -> the hit's thumbnail address, for the hits of recent searches (#135).

    This is what makes the thumbnail route safe: the browser names a hit, never an address, and a
    hit this server has not listed lately is unknown (404). Bounded (`entries`, least recently
    used out first) and forgotten after `seconds`; `remember` only keeps an https address on one
    of the spec's `thumbnail_hosts`, so nothing else can ever be looked up."""

    def __init__(
        self,
        entries: int = THUMB_INDEX_ENTRIES,
        seconds: float = THUMB_INDEX_SECONDS,
        *,
        clock=time.monotonic,
    ):
        self._entries = entries
        self._seconds = seconds
        self._clock = clock
        self._items: OrderedDict[tuple[str, str], tuple[float, str]] = OrderedDict()
        self._lock = threading.Lock()

    def remember(self, spec, result: SearchResult) -> bool:
        """Keep the result's address if it is allowed; True when there is a thumbnail now."""
        url = result.thumbnail_url
        if not url or not usable_thumbnail_url(spec, url):
            return False
        key = (result.source, result.item_id)
        with self._lock:
            self._items[key] = (self._clock() + self._seconds, url)
            self._items.move_to_end(key)
            while len(self._items) > self._entries:
                self._items.popitem(last=False)
        return True

    def lookup(self, source: str, item_id: str) -> str | None:
        key = (source, item_id)
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, url = item
            if self._clock() >= expires:
                del self._items[key]
                return None
            return url

    def __len__(self) -> int:
        return len(self._items)


def usable_thumbnail_url(spec, url: str) -> bool:
    """https, no login, on one of the spec's thumbnail hosts: the only addresses ever fetched."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.username is None
        and parts.password is None
        and bool(host)
        and spec.allows_thumbnail_host(host)
    )


@dataclass
class SearchOutcome:
    results: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, str]] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)  # the sources that were asked
    # For each source that answered: does a next page exist, and did the cap stop it (#102).
    more: dict[str, bool] = field(default_factory=dict)
    capped: dict[str, bool] = field(default_factory=dict)
    # How many hits the whole query has, for each source that answered; None when it does not say.
    # (#104)
    total: dict[str, int | None] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "results": self.results,
            "warnings": self.warnings,
            "sources": self.sources,
            "more": self.more,
            "capped": self.capped,
            "total": self.total,
        }


class SearchService:
    def __init__(
        self,
        registry: Iterable[RegisteredSource],
        settings: Any,
        database: Callable[[], Any],
        context: AdapterContext,
        *,
        source_timeout: float = SOURCE_TIMEOUT,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        thumb_sources: Iterable[str] | None = None,
    ):
        self._entries: dict[str, RegisteredSource] = {}
        for entry in registry:
            if entry.spec.name in self._entries:
                raise ValueError(f"source {entry.spec.name!r} is registered twice")
            self._entries[entry.spec.name] = entry
        self._settings = settings
        self._database = database
        self._context = context
        self._timeout = source_timeout
        self._clock = clock
        self._adapters: dict[str, SourceAdapter] = {}
        self._adapters_lock = threading.Lock()
        self._buckets = {
            name: TokenBucket(
                entry.spec.rate_limit_per_second, entry.spec.burst, clock=clock, sleep=sleep
            )
            for name, entry in self._entries.items()
        }
        self._cache = ResultCache(clock=clock)
        # The thumbnails (#135): which sources can have them served (the app wires a fetcher for
        # the source's egress; None = every source that declares thumbnail hosts) and where the
        # addresses of the listed hits are kept.
        self._thumb_sources = None if thumb_sources is None else frozenset(thumb_sources)
        self.thumb_index = ThumbIndex(clock=clock)
        # The key of the log tag: random per process, never stored or logged (see the module doc).
        self._tag_key = secrets.token_bytes(32)
        self._busy: set[int] = set()
        self._busy_lock = threading.Lock()
        # account id -> how many download resolves are running for it (see resolve()).
        self._resolving: dict[int, int] = {}
        self._resolving_lock = threading.Lock()

    # -- the sources ------------------------------------------------------------------------

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._entries)

    def spec(self, name: str):
        entry = self._entries.get(name)
        if entry is None:
            raise UnknownSource(f"unknown search source {name!r}")
        return entry.spec

    def adapter(self, name: str) -> SourceAdapter:
        """The adapter, built on first use (its SafeFetcher is shared, see `AdapterContext`)."""
        entry = self._entries.get(name)
        if entry is None:
            raise UnknownSource(f"unknown search source {name!r}")
        with self._adapters_lock:
            adapter = self._adapters.get(name)
            if adapter is None:
                adapter = self._adapters[name] = entry.factory(self._context)
        return adapter

    def default_enabled(self, name: str) -> bool:
        """The .env's say: named in SEARCH_SOURCES, or (empty list) the spec's default."""
        chosen = tuple(getattr(self._settings, "search_sources", ()) or ())
        if chosen:
            return name in chosen
        return self.spec(name).enabled_by_default

    def enabled(self, name: str) -> bool:
        """An admin's switch in app_state wins; without one the .env decides."""
        self.spec(name)
        db = self._database()
        if db is not None:
            stored = dbmod.get_state(db, STATE_KEY.format(name=name))
            if stored in ("0", "1"):
                return stored == "1"
        return self.default_enabled(name)

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.spec(name)
        db = self._database()
        if db is None:
            raise StateUnavailable("the database is not available")
        dbmod.set_state(db, STATE_KEY.format(name=name), "1" if enabled else "0")

    def enabled_names(self) -> list[str]:
        return [name for name in self._entries if self.enabled(name)]

    def sources_view(self) -> list[dict[str, Any]]:
        """GET /api/search/sources: what the page needs, in registry order, no secrets."""
        return [entry.spec.public_view(self.enabled(name)) for name, entry in self._entries.items()]

    def serves_thumbnails(self, name: str) -> bool:
        """Does this source have thumbnails that this app can fetch?"""
        if not self.spec(name).thumbnail_hosts:
            return False
        return self._thumb_sources is None or name in self._thumb_sources

    def query_tag(self, query: str) -> str:
        """What the log gets instead of the query: a keyed, truncated digest (see module doc)."""
        return hmac.new(self._tag_key, query.encode(), hashlib.sha256).hexdigest()[:8]

    # -- resolving one download --------------------------------------------------------------

    def resolve(self, name: str, item_id: str, deadline: float, account_id: int):
        """`adapter.resolve(item_id)`, with the fairness rules a download must obey too (#86).

        The same token bucket a search uses is acquired first, so a page that resolves many
        results cannot hammer a source. One account may have `MAX_RESOLVING_PER_ACCOUNT`
        resolves in flight; more raises `SearchBusy` (the route answers 429). The adapter runs
        in the caller's worker thread and must honour `deadline`.
        """
        spec = self.spec(name)
        with self._resolving_lock:
            running = self._resolving.get(account_id, 0)
            if running >= MAX_RESOLVING_PER_ACCOUNT:
                raise SearchBusy(
                    "a download of this account is still being prepared; try again in a moment"
                )
            self._resolving[account_id] = running + 1
        try:
            if not self._buckets[name].acquire(deadline):
                raise SourceError(f"{spec.label} is being asked too often; try again in a moment")
            return self.adapter(name).resolve(item_id, deadline)
        finally:
            with self._resolving_lock:
                running = self._resolving.get(account_id, 1) - 1
                if running:
                    self._resolving[account_id] = running
                else:
                    self._resolving.pop(account_id, None)

    # -- the search -------------------------------------------------------------------------

    def _run_source(
        self, name: str, query: str, limit: int, offset: int, deadline: float
    ) -> SearchList:
        """One page of one source, in a worker thread: cache, rate limit, the adapter, a tidy-up.

        The answer's `more` says whether a next page exists; the source's cap (`max_hits`, at
        most MAX_HITS) ends the paging however many hits the source has.
        """
        spec = self.spec(name)
        key = ResultCache.key(name, query, limit, offset)
        cached = self._cache.get(key)
        if cached is not None:
            self._remember_thumbnails(spec, cached)  # the index may have forgotten them
            return cached
        if offset >= min(MAX_HITS, spec.max_hits):
            return SearchList(more=False)  # past the cap: no request at all
        if not self._buckets[name].acquire(deadline):
            raise SourceError(f"{spec.label} is being asked too often; try again in a moment")
        results = self.adapter(name).search(query, limit, deadline, offset)
        more = getattr(results, "more", None)
        if more is None:  # the adapter cannot tell: a full page may be followed by another
            more = len(results) >= limit
        tidy = SearchList(more=more, total=_clean_total(getattr(results, "total", None)))
        for result in results[:limit]:
            if result.source != name:
                raise SourceError(f"{spec.label} answered with a result of another source")
            title = " ".join(result.title.split())[:MAX_TITLE] or "(untitled)"
            tidy.append(SearchResult(**{**result.__dict__, "title": title}))
        # A hit keeps its thumbnail only if this app may fetch it; the rest is dropped here, so
        # the page is never told about a picture it cannot get.
        tidy[:] = self._with_thumbnails(spec, tidy)
        self._cache.put(key, tidy)
        return tidy

    def _with_thumbnails(self, spec, results: list[SearchResult]) -> list[SearchResult]:
        usable = self.serves_thumbnails(spec.name)
        kept: list[SearchResult] = []
        for result in results:
            if result.thumbnail_url and not (usable and self.thumb_index.remember(spec, result)):
                result = SearchResult(**{**result.__dict__, "thumbnail_url": ""})
            kept.append(result)
        return kept

    def _remember_thumbnails(self, spec, results: list[SearchResult]) -> None:
        for result in results:
            if result.thumbnail_url:
                self.thumb_index.remember(spec, result)

    async def _ask(self, name: str, query: str, limit: int, offset: int = 0) -> tuple[str, Any]:
        deadline = self._clock() + self._timeout
        try:
            # The adapter gets the deadline and is expected to honour it; the grace second is
            # for one that does not, so a hung source becomes a warning, not a hung request.
            results = await asyncio.wait_for(
                asyncio.to_thread(self._run_source, name, query, limit, offset, deadline),
                timeout=self._timeout + 1.0,
            )
        except SourceError as error:
            return name, error
        except TimeoutError:
            label = self.spec(name).label
            return name, SourceError(f"{label} did not answer within {self._timeout:.0f} seconds")
        except Exception:  # a bug in an adapter must not take the other sources down
            logger.exception("search source failed", extra={"source": name})
            return name, SourceError(f"{self.spec(name).label} failed unexpectedly")
        return name, results

    async def search(
        self,
        query: object,
        account_id: int,
        sources: Iterable[str] | None = None,
        limit: int = DEFAULT_LIMIT,
        pages: Mapping[str, int] | None = None,
    ) -> SearchOutcome:
        """Raises InvalidQuery, InvalidPage and UnknownSource (422), SearchBusy (429),
        NoSourceEnabled (503).

        `pages` maps a source to the page (1..MAX_PAGES) of `limit` hits to answer; a source that
        is not in it answers page 1. Only a source that is asked may be named.
        """
        text = validate_query(query)
        wanted = list(sources) if sources is not None else list(self._entries)
        for name in wanted:
            self.spec(name)  # UnknownSource for a name that is not registered
        pages = dict(pages or {})
        for name, page in pages.items():
            self.spec(name)
            if name not in wanted:
                raise InvalidPage(f"page names the source {name!r}, which is not asked")
            if isinstance(page, bool) or not isinstance(page, int) or not 1 <= page <= MAX_PAGES:
                raise InvalidPage(f"the page of a source is a number from 1 to {MAX_PAGES}")
        enabled = [name for name in self._entries if name in wanted and self.enabled(name)]
        if not enabled:
            raise NoSourceEnabled("no search source is switched on")
        with self._busy_lock:
            if account_id in self._busy:
                raise SearchBusy("a search of this account is still running")
            self._busy.add(account_id)
        started = self._clock()
        try:
            answers = await asyncio.gather(
                *(
                    self._ask(name, text, limit, (pages.get(name, 1) - 1) * limit)
                    for name in enabled
                )
            )
        finally:
            with self._busy_lock:
                self._busy.discard(account_id)
        outcome = SearchOutcome(sources=enabled)
        for name, answer in answers:
            if isinstance(answer, SourceError):
                outcome.warnings.append({"source": name, "message": str(answer)})
            else:
                outcome.results.extend(result.as_dict() for result in answer)
                offset = (pages.get(name, 1) - 1) * limit
                cap = min(MAX_HITS, self.spec(name).max_hits)
                more = bool(answer.more)
                reached = offset + limit >= cap
                outcome.more[name] = more and not reached
                outcome.capped[name] = more and reached
                outcome.total[name] = answer.total
        # Never the query itself: its length and a short hash are enough to see repeats.
        logger.info(
            "search",
            extra={
                "sources": enabled,
                "query_len": len(text),
                "query_tag": self.query_tag(text),
                "results": len(outcome.results),
                "pages": pages,
                "failed": [warning["source"] for warning in outcome.warnings],
                "seconds": round(self._clock() - started, 3),
            },
        )
        return outcome
