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
import contextlib
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .. import accounts
from .. import db as dbmod
from ..safefetch import FetchError, check_url
from ..state_keys import SEARCH_SOURCE_ENABLED as STATE_KEY
from . import AdapterContext, RegisteredSource
from .base import (
    EpisodeList,
    EpisodeResult,
    EpisodeSource,
    SearchList,
    SearchResult,
    SourceAdapter,
    SourceError,
    ThumbnailRef,
    validate_query,
)

logger = logging.getLogger(__name__)

SOURCE_TIMEOUT = 15.0
CACHE_SECONDS = 600.0
CACHE_ENTRIES = 200
PAGE_SIZE = 50  # one source page asked from an adapter, cached as a whole
FIRST_SLICE = 10  # the first answer shows this many hits per source (#142)
MORE_SLICE = 25  # every "load more" adds this many (#142)
MAX_HITS = 500  # per source and search; the page stops "load all" here
MAX_PAGES = MAX_HITS // PAGE_SIZE
DEFAULT_LIMIT = PAGE_SIZE
MAX_TITLE = 300
# YouTube is the one source whose first page is expensive: a smaller first request is much faster.
# Once more hits are wanted it asks for 50 and then 100 (the source's cap), so it is never asked
# more often than before (#142).
YOUTUBE_SLICES = (10, 50, 100)

# One account may have this many `resolve()` calls in flight (a download request). The search
# itself stays at one. The cap keeps a single account from occupying the shared thread pool.
MAX_RESOLVING_PER_ACCOUNT = 2


class UnknownSource(ValueError):
    """A source name that is not in the registry."""


class InvalidPage(ValueError):
    """A page number outside 1..MAX_PAGES, or for a source that is not asked."""


class UnknownHit(LookupError):
    """A hit this server did not list lately (never listed, or forgotten): nothing to open."""


class SourceUnavailable(Exception):
    """The source cannot be used now (a missing API key): `reason` is the machine reason."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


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


@dataclass(frozen=True)
class ThumbTarget:
    """What the thumbnail index keeps for one hit: a direct address or a lazy lookup (#145)."""

    url: str = ""
    ref: ThumbnailRef | None = None


class ThumbIndex:
    """(source, item id) -> the hit's thumbnail target, for the hits of recent searches (#135).

    This is what makes the thumbnail route safe: the browser names a hit, never an address, and a
    hit this server has not listed lately is unknown (404). Bounded (`entries`, least recently
    used out first) and forgotten after `seconds`; `remember` only keeps an https address on one
    of the spec's `thumbnail_hosts`, and `remember_ref` only keeps a validated lazy reference
    (#145), so nothing else can ever be looked up."""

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
        self._items: OrderedDict[tuple[str, str], tuple[float, ThumbTarget]] = OrderedDict()
        self._lock = threading.Lock()

    def remember(self, spec, result: SearchResult) -> bool:
        """Keep the result's direct address if it is allowed; True when there is one now."""
        if spec.thumbnail_provider:
            return False  # a provider source is ref-only, so the token gate cannot be bypassed
        url = result.thumbnail_url
        if not url or not usable_thumbnail_url(spec, url):
            return False
        return self._remember(result, ThumbTarget(url=url))

    def remember_ref(self, spec, result: SearchResult) -> bool:
        """Keep a validated lazy reference; the resolver is wired by main.py (#145)."""
        ref = getattr(result, "thumbnail_ref", None)
        if not usable_thumbnail_ref(spec, ref):
            return False
        return self._remember(result, ThumbTarget(ref=ref))

    def _remember(self, result: SearchResult, target: ThumbTarget) -> bool:
        key = (result.source, result.item_id)
        with self._lock:
            self._items[key] = (self._clock() + self._seconds, target)
            self._items.move_to_end(key)
            while len(self._items) > self._entries:
                self._items.popitem(last=False)
        return True

    def lookup(self, source: str, item_id: str) -> ThumbTarget | None:
        key = (source, item_id)
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, target = item
            if self._clock() >= expires:
                del self._items[key]
                return None
            return target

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


def usable_thumbnail_ref(spec, ref: ThumbnailRef | None) -> bool:
    """A lazy reference may be kept only for the spec's own, known provider (#145)."""
    if not isinstance(ref, ThumbnailRef):
        return False
    return (
        spec.thumbnail_provider == ref.provider
        and ref.kind in ("movie", "series")
        and (bool(ref.imdb_id) or bool(ref.title))
    )


EPISODE_PAGE_FIRST = 5  # the newest episodes a podcast hit shows first (#136)
EPISODE_PAGE_MORE = 20  # then this many per click
MAX_EPISODES = 100  # per podcast and search; the directory's list is cut here
EPISODE_PAGES = (EPISODE_PAGE_FIRST, EPISODE_PAGE_MORE)
_CHANNEL_ID = re.compile(r"UC[0-9A-Za-z_-]{22}")


class TtlMap:
    """A bounded map whose entries are forgotten after `seconds` (least recently used first out)."""

    def __init__(self, entries: int, seconds: float, *, clock=time.monotonic):
        self._entries = entries
        self._seconds = seconds
        self._clock = clock
        self._items: OrderedDict[Any, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, key: Any, value: Any) -> None:
        with self._lock:
            self._items[key] = (self._clock() + self._seconds, value)
            self._items.move_to_end(key)
            while len(self._items) > self._entries:
                self._items.popitem(last=False)

    def get(self, key: Any) -> Any:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires, value = item
            if self._clock() >= expires:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return value

    def __len__(self) -> int:
        return len(self._items)


@dataclass(frozen=True)
class HitRef:
    """What the server knows about a hit that the page must never be told (#136): where the show's
    feed is, which channel a video belongs to, or which episode of which feed an episode is. The
    page names a hit by `{source, item_id}`; everything else is looked up here."""

    kind: str  # "podcast" | "channel" | "episode"
    feed_url: str = ""
    channel_id: str = ""
    guid: str = ""
    enclosure_url: str = ""
    podcast_id: str = ""  # an episode: the item id of its show
    title: str = ""  # the show's or channel's name, for the folder prefill


def usable_feed_url(url: str) -> str:
    """The feed address in the form the podcast flow stores (`check_url`'s), or "" when it is not
    one (not http(s), a login in it, a bad host or port). Only syntax; the fetch checks the rest."""
    try:
        return check_url(url).url
    except FetchError:
        return ""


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


@dataclass
class SourceSlice:
    """One source's part of an answer (#142): the hits of [offset, offset+limit), or a warning."""

    source: str
    results: list[dict[str, Any]] = field(default_factory=list)
    warning: str = ""
    more: bool = False  # another slice exists (inside the cached page or on a next page)
    capped: bool = False  # the source has more, but the source's cap stops it
    total: int | None = None

    def as_event(self) -> dict[str, Any]:
        event: dict[str, Any] = {
            "type": "source",
            "source": self.source,
            "results": self.results,
            "more": self.more,
            "capped": self.capped,
            "total": self.total,
        }
        if self.warning:
            event["warning"] = self.warning
        return event


@dataclass
class _SourceData:
    """The raw hits of one slice and what the source said about more/total (server-side)."""

    results: list[SearchResult]
    more: bool = False
    capped: bool = False
    total: int | None = None


class SearchStream:
    """The first answer of one search, source by source (#142).

    The service holds the account's search slot until the last source has answered (or the client
    goes away), so this is still one search of the account, not several. The route returns the
    events as NDJSON; the page shows each source's section as soon as its event arrives.
    """

    def __init__(
        self,
        service: SearchService,
        text: str,
        account_id: int,
        names: list[str],
        *,
        offset: int,
        limit: int,
        batch: tuple[str, int],
        started: float,
    ):
        self._service = service
        self._text = text
        self._account_id = account_id
        self._names = names
        self._offset = offset
        self._limit = limit
        self._batch = batch
        self._started = started
        self._released = False
        self._logged = False
        self._results = 0
        self._failed: list[str] = []

    def close(self) -> None:
        self._release()
        self._log()

    def _release(self) -> None:
        if self._released:
            return
        self._released = True
        self._service._release_batch(self._account_id, self._batch)

    def _log(self) -> None:
        if self._logged:
            return
        self._logged = True
        self._service._log_search(
            self._names,
            self._text,
            self._results,
            self._failed,
            self._started,
            offset=self._offset,
            limit=self._limit,
        )

    @staticmethod
    def _line(event: dict[str, Any]) -> str:
        return json.dumps(event, ensure_ascii=False) + "\n"

    async def events(self) -> AsyncIterator[str]:
        pending: set[asyncio.Task[SourceSlice]] = set()
        try:
            yield self._line(
                {
                    "type": "start",
                    "sources": self._names,
                    "offset": self._offset,
                    "limit": self._limit,
                }
            )
            tasks = [
                asyncio.create_task(
                    self._service._ask_slice(
                        name, self._text, self._offset, self._limit, self._account_id
                    )
                )
                for name in self._names
            ]
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    slice_ = task.result()
                    if slice_.warning:
                        self._failed.append(slice_.source)
                    else:
                        self._results += len(slice_.results)
                    yield self._line(slice_.as_event())
            yield self._line({"type": "done", "results": self._results, "failed": self._failed})
        finally:
            for task in pending:
                task.cancel()
            self._release()
            self._log()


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
        thumb_providers: Iterable[str] = (),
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
        # Which lazy thumbnail providers are actually wired (#145). A source that names a
        # provider not in this set advertises no picture at all; without a TMDb token main.py
        # passes an empty set and the source stays compact.
        self._thumb_providers = frozenset(thumb_providers)
        self.thumb_index = ThumbIndex(clock=clock)
        # Subscribable hits and episodes (#136): what the page may not know, held server-side.
        self.hit_index = TtlMap(THUMB_INDEX_ENTRIES, THUMB_INDEX_SECONDS, clock=clock)
        self._episode_cache = TtlMap(CACHE_ENTRIES, CACHE_SECONDS, clock=clock)
        # The key of the log tag: random per process, never stored or logged (see the module doc).
        self._tag_key = secrets.token_bytes(32)
        self._busy: set[int] = set()
        self._busy_lock = threading.Lock()
        # The first search of an account and its slices (#142): account -> (query tag, requests
        # in flight, started, generation). A slice of the same query is part of the same search;
        # another query is busy. A reservation older than a search can run is treated as free, so
        # a dropped response cannot keep the account blocked (#142 review).
        self._batches: dict[int, tuple[str, int, float, int]] = {}
        self._batch_lock = threading.Lock()
        self._batch_generation = 0
        # Wired by main after the ThumbService exists (#142): source, item ids of the first slice.
        self._thumb_prewarm: Callable[[str, list[str]], None] | None = None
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

    def unavailable_reason(self, name: str) -> str | None:
        """Why this source cannot be used right now (a missing API key), or None (#136)."""
        self.spec(name)
        check = self._entries[name].unavailable
        return check(self._settings) if check is not None else None

    def enabled(self, name: str) -> bool:
        """An admin's switch in app_state wins; without one the .env decides. A source that is
        unavailable is never enabled."""
        self.spec(name)
        if self.unavailable_reason(name):
            return False
        db = self._database()
        if db is not None:
            stored = dbmod.get_state(db, STATE_KEY.format(name=name))
            if stored in ("0", "1"):
                return stored == "1"
        return self.default_enabled(name)

    def set_enabled(self, name: str, enabled: bool) -> None:
        self.spec(name)
        reason = self.unavailable_reason(name)
        if enabled and reason:
            raise SourceUnavailable(reason)
        db = self._database()
        if db is None:
            raise StateUnavailable("the database is not available")
        dbmod.set_state(db, STATE_KEY.format(name=name), "1" if enabled else "0")

    def enabled_names(self) -> list[str]:
        return [name for name in self._entries if self.enabled(name)]

    def sources_view(self) -> list[dict[str, Any]]:
        """GET /api/search/sources: what the page needs, in registry order, no secrets."""
        views = []
        for name, entry in self._entries.items():
            view = entry.spec.public_view(self.enabled(name))
            reason = self.unavailable_reason(name)
            if reason:  # only a source that cannot be used says so (#136); the rest is as before
                view["available"] = False
                view["unavailable_reason"] = reason
            if self.serves_thumbnails(name) and entry.spec.thumbnail_provider:
                # The page's switch for the provider's required attribution (#145). The provider
                # name is not a secret; the token and every address stay server-side.
                view["thumbnail_provider"] = entry.spec.thumbnail_provider
            views.append(view)
        return views

    def serves_thumbnails(self, name: str) -> bool:
        """Does this source have thumbnails that this app can fetch?"""
        spec = self.spec(name)
        if not spec.has_thumbnails:
            return False
        if spec.thumbnail_provider and spec.thumbnail_provider not in self._thumb_providers:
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
        with self._account_slot(account_id):
            if not self._buckets[name].acquire(deadline):
                raise SourceError(f"{spec.label} is being asked too often; try again in a moment")
            return self.adapter(name).resolve(item_id, deadline)

    # -- the items of a Mediathek programme (#154) ---------------------------------------------

    def programme(self, name: str, topic: str, broadcaster: str, offset: int, deadline: float):
        """One page of a programme's newest items, asked through the source's token bucket like a
        search (so the 1 request/s of the source holds for the poller too). Raises
        UnknownSource, SourceUnavailable, NoSourceEnabled and SourceError."""
        spec = self.spec(name)
        reason = self.unavailable_reason(name)
        if reason:
            raise SourceUnavailable(reason)
        if not self.enabled(name):
            raise NoSourceEnabled("this search source is switched off")
        adapter = self.adapter(name)
        listing = getattr(adapter, "programme", None)
        if listing is None:
            raise UnknownSource(f"{name} has no programmes")
        if not self._buckets[name].acquire(deadline):
            raise SourceError(f"{spec.label} is being asked too often; try again in a moment")
        return listing(topic, broadcaster, offset, deadline)

    def programme_of(self, name: str, item_id: str) -> tuple[str, str] | None:
        """The (programme, broadcaster) of a hit of a search this server answered lately."""
        found = getattr(self.adapter(name), "programme_of", None)
        return found(item_id) if found is not None else None

    @contextlib.contextmanager
    def _account_slot(self, account_id: int):
        """At most `MAX_RESOLVING_PER_ACCOUNT` downloads or episode lists of one account at a
        time (more raises `SearchBusy`, the route answers 429)."""
        with self._resolving_lock:
            running = self._resolving.get(account_id, 0)
            if running >= MAX_RESOLVING_PER_ACCOUNT:
                raise SearchBusy(
                    "a request of this account is still being prepared; try again in a moment"
                )
            self._resolving[account_id] = running + 1
        try:
            yield
        finally:
            with self._resolving_lock:
                running = self._resolving.get(account_id, 1) - 1
                if running:
                    self._resolving[account_id] = running
                else:
                    self._resolving.pop(account_id, None)

    # -- the episodes of a podcast hit (#136) -------------------------------------------------

    def episodes(
        self, name: str, item_id: str, offset: int, limit: int, deadline: float, account_id: int
    ) -> EpisodeList:
        """The `limit` episodes from `offset` of a podcast hit this server listed lately.

        `limit` is 5 (the first page) or 20 (every click on "more"), and at most `MAX_EPISODES`
        are reachable. Raises UnknownSource, SourceUnavailable, NoSourceEnabled, InvalidPage,
        UnknownHit (404), SearchBusy (429) and SourceError. The answer is cached for ten minutes
        and asked through the source's token bucket like a search.
        """
        spec = self.spec(name)
        reason = self.unavailable_reason(name)
        if reason:
            raise SourceUnavailable(reason)
        if not self.enabled(name):
            raise NoSourceEnabled("this search source is switched off")
        if (
            isinstance(offset, bool)
            or isinstance(limit, bool)
            or limit not in EPISODE_PAGES
            or not isinstance(offset, int)
            or offset < 0
            or offset + limit > MAX_EPISODES
        ):
            raise InvalidPage(
                f"episodes come {EPISODE_PAGE_FIRST} or {EPISODE_PAGE_MORE} at a time"
            )
        ref = self.hit_index.get((name, item_id))
        if ref is None or ref.kind != "podcast":
            raise UnknownHit("this podcast was not in a recent search")
        adapter = self.adapter(name)
        if not isinstance(adapter, EpisodeSource):
            raise UnknownHit("this source has no episodes")
        key = (name, item_id, offset, limit)
        cached = self._episode_cache.get(key)
        if cached is not None:
            self._remember_episodes(spec, item_id, cached)
            return EpisodeList(cached, more=cached.more)
        with self._account_slot(account_id):
            if not self._buckets[name].acquire(deadline):
                raise SourceError(f"{spec.label} is being asked too often; try again in a moment")
            found = adapter.episodes(item_id, offset, limit, deadline)
        tidy = EpisodeList(
            more=bool(getattr(found, "more", False)) and offset + limit < MAX_EPISODES
        )
        for episode in list(found)[:limit]:
            title = " ".join(episode.title.split())[:MAX_TITLE] or "(untitled)"
            tidy.append(EpisodeResult(**{**episode.__dict__, "source": name, "title": title}))
        tidy[:] = self._remember_episodes(spec, item_id, tidy)
        self._episode_cache.put(key, tidy)
        return tidy

    def _remember_episodes(self, spec, podcast_id: str, episodes) -> list[EpisodeResult]:
        """Keep what the download of an episode needs, and its picture, server-side."""
        ref = self.hit_index.get((spec.name, podcast_id))
        kept: list[EpisodeResult] = []
        for episode in episodes:
            if ref is not None:
                self.hit_index.put(
                    (spec.name, episode.item_id),
                    HitRef(
                        "episode",
                        feed_url=ref.feed_url,
                        guid=episode.guid,
                        enclosure_url=episode.enclosure_url,
                        podcast_id=podcast_id,
                        title=episode.title,
                    ),
                )
            if episode.thumbnail_url and not (
                self.serves_thumbnails(spec.name) and self.thumb_index.remember(spec, episode)
            ):
                episode = EpisodeResult(**{**episode.__dict__, "thumbnail_url": ""})
            kept.append(episode)
        return kept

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
            self._remember(spec, cached)  # the indexes may have forgotten them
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
        tidy[:] = self._prepare(spec, tidy)
        self._cache.put(key, tidy)
        return tidy

    def _prepare(self, spec, results: list[SearchResult]) -> list[SearchResult]:
        """A hit keeps its thumbnail and its feed or channel only if this app may use them: the
        rest is cleared, so the page is never told about a picture it cannot get or a
        subscription that cannot be made. What is kept goes into the server-side indexes."""
        usable = self.serves_thumbnails(spec.name)
        kept: list[SearchResult] = []
        for result in results:
            changes: dict[str, Any] = {}
            # A provider source never takes a direct address: only its resolver may produce the
            # picture, so a missing token cannot be bypassed with an image URL (#145).
            if result.thumbnail_url and (
                not usable
                or bool(spec.thumbnail_provider)
                or not self.thumb_index.remember(spec, result)
            ):
                changes["thumbnail_url"] = ""
            if result.thumbnail_ref is not None and not (
                usable and self.thumb_index.remember_ref(spec, result)
            ):
                changes["thumbnail_ref"] = None
            feed = usable_feed_url(result.feed_url) if result.feed_url else ""
            if result.kind != "podcast" or not feed:
                feed = ""
            if feed != result.feed_url:
                changes["feed_url"] = feed
            channel = result.channel_id if _CHANNEL_ID.fullmatch(result.channel_id) else ""
            if channel != result.channel_id:
                changes["channel_id"] = channel
            if changes:
                result = SearchResult(**{**result.__dict__, **changes})
            self._index_ref(spec, result)
            kept.append(result)
        return kept

    def remember_hits(self, source: str, results: list[SearchResult]) -> list[SearchResult]:
        """Hits the server listed itself (the tiles of a channel popup, #150) become hits like
        those of a search: their picture goes into the thumbnail index (only an https address on
        the spec's own hosts is kept) and their channel into the hit index, so the page can name
        them by `{source, item_id}` for a picture, a download or a subscription. Returns the hits
        as they are kept (a picture or channel that is not usable is cleared)."""
        return self._prepare(self.spec(source), results)

    def _index_ref(self, spec, result: SearchResult) -> None:
        if result.kind == "podcast" and result.feed_url:
            ref = HitRef("podcast", feed_url=result.feed_url, title=result.title)
        elif result.channel_id:
            name = result.suggested_metadata.get("channel") or result.title
            ref = HitRef("channel", channel_id=result.channel_id, title=str(name))
        else:
            return
        self.hit_index.put((spec.name, result.item_id), ref)

    def _remember(self, spec, results: list[SearchResult]) -> None:
        for result in results:
            if result.thumbnail_url:
                self.thumb_index.remember(spec, result)
            elif result.thumbnail_ref is not None:
                self.thumb_index.remember_ref(spec, result)
            self._index_ref(spec, result)

    def _views(self, results: list[SearchResult], account_id: int) -> list[dict[str, Any]]:
        """The hits as the page gets them. `subscribed` is the asking account's own state (the
        cached hits are shared between accounts), so it is added here, never cached."""
        followed: tuple[set[str], dict[str, int]] | None = None
        programmes: dict[tuple[str, str], int] | None = None  # Mediathek, read once per page
        views: list[dict[str, Any]] = []
        for result in results:
            view = result.as_dict()
            kind = result.subscribe_kind
            if kind:
                if kind == "mediathek":
                    if programmes is None:
                        programmes = self._followed_programmes(account_id)
                    self._mark_programme(view, result, programmes)
                    views.append(view)
                    continue
                if followed is None:
                    followed = self._followed(account_id)
                view["subscribed"] = (
                    (result.feed_url in followed[0])
                    if kind == "podcast"
                    else (result.channel_id in followed[1])
                )
                if kind == "channel" and view["subscribed"]:
                    # which subscription, so the download dialog can show its run (#144)
                    view["subscription_id"] = followed[1][result.channel_id]
            views.append(view)
        return views

    def _followed_programmes(self, account_id: int) -> dict[tuple[str, str], int]:
        """The Mediathek programmes the account follows: one query (#154); {} if unreadable."""
        from .. import mediathek_subscriptions  # lazy: it imports this package

        db = self._database()
        if db is None:
            return {}
        try:
            return mediathek_subscriptions.followed_programmes(db, account_id)
        except Exception:  # the page still shows its hits
            logger.warning("followed programmes not read", exc_info=True)
            return {}

    @staticmethod
    def _mark_programme(
        view: dict[str, Any], result: SearchResult, programmes: dict[tuple[str, str], int]
    ) -> None:
        """`subscribed` (and which subscription) of a Mediathek episode: the account follows its
        programme on its broadcaster, or on any broadcaster (#154)."""
        from .. import mediathek_subscriptions  # lazy: it imports this package

        found = mediathek_subscriptions.lookup_programme(
            programmes, result.programme, result.broadcaster
        )
        view["subscribed"] = found is not None
        if found is not None:
            view["subscription_id"] = found

    def _followed(self, account_id: int) -> tuple[set[str], dict[str, int]]:
        db = self._database()
        if db is None:
            return set(), {}
        try:
            return accounts.followed_refs(db, account_id)
        except Exception:  # the page still shows its hits, just not who follows what
            logger.warning("followed subscriptions not read", exc_info=True)
            return set(), {}

    # -- the first answer source by source, and the slices after it (#142) -------------------

    def set_thumb_prewarm(self, prewarm: Callable[[str, list[str]], None]) -> None:
        """Wire the thumbnail cache's low-priority warmer (main does it after both exist)."""
        self._thumb_prewarm = prewarm

    def _batch_tag(self, text: str) -> str:
        """The full keyed digest that says "the same search" without keeping the query."""
        return hmac.new(self._tag_key, text.encode(), hashlib.sha256).hexdigest()

    def _acquire_batch(self, account_id: int, text: str, *, initial: bool) -> tuple[str, int]:
        """Reserve the account's search, or one slice of it. Returns (query tag, generation)."""
        key = self._batch_tag(text)
        now = self._clock()
        with self._batch_lock:
            current = self._batches.get(account_id)
            if current is not None and now - current[2] > SOURCE_TIMEOUT + 10.0:
                # No legitimate search can last this long: a dropped response never released it.
                self._batches.pop(account_id, None)
                current = None
            if current is not None:
                if initial or current[0] != key:
                    raise SearchBusy("a search of this account is still running")
                self._batches[account_id] = (key, current[1] + 1, current[2], current[3])
                return key, current[3]
            self._batch_generation += 1
            generation = self._batch_generation
            self._batches[account_id] = (key, 1, now, generation)
        return key, generation

    def _release_batch(self, account_id: int, batch: tuple[str, int]) -> None:
        key, generation = batch
        with self._batch_lock:
            current = self._batches.get(account_id)
            if current is None or current[0] != key or current[3] != generation:
                return
            if current[1] <= 1:
                self._batches.pop(account_id, None)
            else:
                self._batches[account_id] = (key, current[1] - 1, current[2], generation)

    def _prepare_slice(
        self,
        query: object,
        sources: Iterable[str] | None,
        offset: object,
        limit: object,
    ) -> tuple[str, list[str], int, int]:
        text = validate_query(query)
        wanted = list(sources) if sources is not None else list(self._entries)
        for name in wanted:
            self.spec(name)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise InvalidPage("offset must be a whole number of at least zero")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= PAGE_SIZE:
            raise InvalidPage(f"limit must be a whole number from 1 to {PAGE_SIZE}")
        enabled = [name for name in self._entries if name in wanted and self.enabled(name)]
        if not enabled:
            raise NoSourceEnabled("no search source is switched on")
        return text, enabled, offset, limit

    def open_stream(
        self,
        query: object,
        account_id: int,
        sources: Iterable[str] | None = None,
    ) -> SearchStream:
        """Validate and reserve the account's search slot; the route then streams the events."""
        text, names, offset, limit = self._prepare_slice(query, sources, 0, FIRST_SLICE)
        batch = self._acquire_batch(account_id, text, initial=True)
        return SearchStream(
            self,
            text,
            account_id,
            names,
            offset=offset,
            limit=limit,
            batch=batch,
            started=self._clock(),
        )

    async def slice(
        self,
        query: object,
        account_id: int,
        sources: Iterable[str] | None = None,
        offset: object = 0,
        limit: object = MORE_SLICE,
    ) -> SearchOutcome:
        """The next `limit` hits from `offset` of one (or more) sources of the same search."""
        text, names, offset, limit = self._prepare_slice(query, sources, offset, limit)
        batch = self._acquire_batch(account_id, text, initial=False)
        started = self._clock()
        try:
            answers = await asyncio.gather(
                *(self._ask_slice(name, text, offset, limit, account_id) for name in names)
            )
        finally:
            self._release_batch(account_id, batch)
        outcome = SearchOutcome(sources=names)
        for answer in answers:
            if answer.warning:
                outcome.warnings.append({"source": answer.source, "message": answer.warning})
            else:
                outcome.results.extend(answer.results)
                outcome.more[answer.source] = answer.more
                outcome.capped[answer.source] = answer.capped
                outcome.total[answer.source] = answer.total
        self._log_search(
            names,
            text,
            len(outcome.results),
            [warning["source"] for warning in outcome.warnings],
            started,
            offset=offset,
            limit=limit,
        )
        return outcome

    async def _ask_slice(
        self, name: str, text: str, offset: int, limit: int, account_id: int
    ) -> SourceSlice:
        deadline = self._clock() + self._timeout
        try:
            data = await asyncio.wait_for(
                asyncio.to_thread(self._run_slice, name, text, offset, limit, deadline),
                timeout=self._timeout + 1.0,
            )
        except SourceError as error:
            return SourceSlice(name, warning=str(error))
        except TimeoutError:
            label = self.spec(name).label
            return SourceSlice(
                name,
                warning=f"{label} did not answer within {self._timeout:.0f} seconds",
            )
        except Exception:
            logger.exception("search source failed", extra={"source": name})
            return SourceSlice(name, warning=f"{self.spec(name).label} failed unexpectedly")
        views = self._views(data.results, account_id)
        if offset == 0 and self._thumb_prewarm is not None:
            shown = [
                result.item_id
                for result in data.results[:FIRST_SLICE]
                if result.thumbnail_url or result.thumbnail_ref is not None
            ]
            if shown:
                try:
                    self._thumb_prewarm(name, shown)
                except Exception:  # a warmer must never take the search down
                    logger.warning("thumbnail prewarm failed", exc_info=True)
        return SourceSlice(name, views, "", data.more, data.capped, data.total)

    def _run_slice(
        self, name: str, text: str, offset: int, limit: int, deadline: float
    ) -> _SourceData:
        spec = self.spec(name)
        cap = min(MAX_HITS, spec.max_hits)
        end = min(offset + limit, cap)
        if end <= offset:
            return _SourceData([])
        if name == "youtube":
            return self._youtube_data(name, text, offset, end, cap, deadline)
        return self._page_data(name, text, offset, end, cap, deadline)

    def _youtube_data(
        self, name: str, text: str, offset: int, end: int, cap: int, deadline: float
    ) -> _SourceData:
        if end <= YOUTUBE_SLICES[0]:
            ask = YOUTUBE_SLICES[0]
        elif end <= YOUTUBE_SLICES[1]:
            ask = YOUTUBE_SLICES[1]
        else:
            ask = min(YOUTUBE_SLICES[2], cap)
        ask = min(ask, cap)
        page = self._run_source(name, text, ask, 0, deadline)
        chosen = list(page)[offset : offset + (end - offset)]
        has_beyond = len(page) > offset + len(chosen)
        more = has_beyond or (bool(page.more) and end < cap)
        capped = bool(page.more) and end >= cap
        return _SourceData(chosen, more=more, capped=capped, total=page.total)

    def _page_data(
        self, name: str, text: str, offset: int, end: int, cap: int, deadline: float
    ) -> _SourceData:
        first_page = (offset // PAGE_SIZE) * PAGE_SIZE
        at = first_page
        collected: list[SearchResult] = []
        page_more = False
        total: int | None = None
        while at < end:
            page = self._run_source(name, text, PAGE_SIZE, at, deadline)
            if total is None:
                total = page.total
            collected.extend(page)
            page_more = bool(page.more)
            if not page_more:
                break
            at += PAGE_SIZE
        rel = offset - first_page
        chosen = collected[rel : rel + (end - offset)]
        has_beyond = len(collected) > rel + len(chosen)
        more = has_beyond or (page_more and end < cap)
        capped = page_more and end >= cap
        return _SourceData(chosen, more=more, capped=capped, total=total)

    def _log_search(
        self,
        names: list[str],
        text: str,
        results: int,
        failed: list[str],
        started: float,
        *,
        offset: int,
        limit: int,
    ) -> None:
        # Never the query itself: its length and a short hash are enough to see repeats.
        logger.info(
            "search",
            extra={
                "sources": names,
                "query_len": len(text),
                "query_tag": self.query_tag(text),
                "results": results,
                "offset": offset,
                "limit": limit,
                "failed": failed,
                "seconds": round(self._clock() - started, 3),
            },
        )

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
                outcome.results.extend(self._views(answer, account_id))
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
