"""Thumbnails of search results (issue #135, overview #86).

The browser never loads a picture from YouTube, archive.org or Wikimedia: it asks
`GET /api/search/thumb?source=<name>&item_id=<id>` and this module answers from its own disk
cache or fetches the picture first. What makes that safe:

* **The address is never the browser's.** It is looked up in the search service's `ThumbIndex`
  (the hits of recent searches). A hit this server did not list lately, an unknown source and a
  source without thumbnails are all `ThumbMiss` (404).
* **Only the source's own hosts.** The address must be https on one of the spec's
  `thumbnail_hosts`, and so must every redirect hop (`allow_host`). The one exception is a source
  with `thumbnail_any_host` (Podcast Index, #136: a show's artwork lives on its own host): any
  host, but https only, public addresses only on every hop, at most three redirects and, like
  every picture fetch here, never any credentials or extra headers.
* **Through `SafeFetcher`** (public addresses only, size and time limits), over the egress of
  that source's search, with the source's honest User-Agent.
* **Only a picture.** At most `MAX_THUMB_BYTES` (512 KiB); PNG, JPEG or WebP decided by the first
  bytes (`logos.sniff_image`, the check of #133), never by the server's Content-Type. An SVG, an
  HTML page or an oversize file is refused and never stored.
* **Fair and bounded.** At most `MAX_CONCURRENT` (4) fetches at the same time, server-wide, and a
  token bucket per source (`SourceSpec.thumb_rate_limit_per_second`) that is NOT the search's
  bucket, so a page of pictures cannot delay a search. A request that waits too long for either
  gets `ThumbBusy` (503); the page shows its placeholder.
* **Cached on disk** under `/config/cache/thumbs/` (never /tmp: that is a tmpfs inside the
  app's memory limit, #113): the file is named by a hash of source and item id, lives 24 hours,
  and the folder holds at most 200 MB, the oldest files going first.

Privacy: nothing here logs a search term or an address's query string. A refusal is logged at
INFO with the source and the reason, and the address without its query (`logos.safe_url`).
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .logos import CONTENT_TYPES, safe_url, sniff_image
from .safefetch import FetchError
from .search.base import InvalidItemId, validate_item_id
from .search.service import SearchService, TokenBucket, UnknownSource, usable_thumbnail_url

logger = logging.getLogger(__name__)

MAX_THUMB_BYTES = 512 * 1024
# Eight pictures at once (#142): Google's image CDN answers a YouTube picture in about 0.2 s
# and allows 10 requests per second, so a screen of ten is full in about a second. The source
# buckets still apply: Internet Archive and LibriVox stay at two per second by their own spec.
MAX_CONCURRENT = 8
ANY_HOST_REDIRECTS = 3  # a source with `thumbnail_any_host` (#136)
CACHE_SECONDS = 24 * 3600.0
CACHE_BYTES = 200 * 1000 * 1000
FETCH_SECONDS = 15.0  # the whole fetch of one picture
WAIT_SECONDS = 10.0  # how long a request waits for a free slot or a token
RESOLVE_SECONDS = 6.0  # the lazy provider lookup gets this share of the wait (#145)
_EXTENSIONS = {content_type: extension for extension, content_type in CONTENT_TYPES.items()}


class ThumbMiss(Exception):
    """No picture to give: the route answers 404. `reason` is for the log, never for the page."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ThumbBusy(Exception):
    """All fetch slots (or the source's tokens) stayed taken: the route answers 503."""


@dataclass(frozen=True)
class Thumb:
    body: bytes
    content_type: str


class ThumbCache:
    """The picture files: `<sha256 of source and item id>.<png|jpg|webp>` in one folder.

    `get` returns a file younger than `seconds` (an older one is deleted); `put` writes a new one
    atomically and then removes the oldest files until the folder is within `max_bytes`. Every
    method survives a missing or unwritable folder: a cache that cannot be used is a cache miss,
    never an error on the page.
    """

    def __init__(
        self,
        directory: Path,
        *,
        seconds: float = CACHE_SECONDS,
        max_bytes: int = CACHE_BYTES,
        clock: Callable[[], float] = time.time,
    ):
        self.directory = directory
        self._seconds = seconds
        self._max_bytes = max_bytes
        self._clock = clock
        self._lock = threading.Lock()

    @staticmethod
    def name(source: str, item_id: str) -> str:
        return hashlib.sha256(f"{source}\0{item_id}".encode()).hexdigest()

    def _paths(self, source: str, item_id: str) -> list[Path]:
        stem = self.name(source, item_id)
        return [self.directory / f"{stem}{extension}" for extension in _EXTENSIONS.values()]

    def get(self, source: str, item_id: str) -> Thumb | None:
        for path in self._paths(source, item_id):
            try:
                age = self._clock() - path.stat().st_mtime
                if age >= self._seconds:
                    path.unlink(missing_ok=True)
                    continue
                body = path.read_bytes()
            except OSError:
                continue
            kind = sniff_image(body)  # the file is checked again: it is only ever served as itself
            if kind is None:
                path.unlink(missing_ok=True)
                continue
            return Thumb(body, kind[0])
        return None

    def put(self, source: str, item_id: str, thumb: Thumb) -> bool:
        extension = _EXTENSIONS.get(thumb.content_type)
        if extension is None or len(thumb.body) > MAX_THUMB_BYTES:
            return False
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            handle, temporary_name = tempfile.mkstemp(
                dir=self.directory, prefix=".thumb.", suffix=".tmp"
            )
            temporary = Path(temporary_name)
            try:
                with os.fdopen(handle, "wb") as out:
                    out.write(thumb.body)
                os.replace(temporary, self.directory / f"{self.name(source, item_id)}{extension}")
            finally:
                temporary.unlink(missing_ok=True)
            for other in self._paths(source, item_id):  # one file per hit, whatever its type
                if other.suffix != extension:
                    other.unlink(missing_ok=True)
        except OSError:
            logger.warning("thumbnail cache not written", exc_info=True)
            return False
        self.prune()
        return True

    def prune(self) -> int:
        """Delete expired files, then the oldest ones until the folder fits; returns how many
        files went. Leftover temporary files of a crash older than an hour go too."""
        removed = 0
        with self._lock:
            try:
                entries = list(self.directory.iterdir())
            except OSError:
                return 0
            now = self._clock()
            files: list[tuple[float, int, Path]] = []
            for path in entries:
                try:
                    info = path.stat()
                except OSError:
                    continue
                if not path.is_file():
                    continue
                stale = now - info.st_mtime >= (3600.0 if path.suffix == ".tmp" else self._seconds)
                if stale:
                    removed += self._unlink(path)
                elif path.suffix != ".tmp":
                    files.append((info.st_mtime, info.st_size, path))
            total = sum(size for _, size, _ in files)
            for _mtime, size, path in sorted(files):
                if total <= self._max_bytes:
                    break
                removed += self._unlink(path)
                total -= size
        return removed

    @staticmethod
    def _unlink(path: Path) -> int:
        try:
            path.unlink()
        except OSError:
            return 0
        return 1


class ThumbService:
    """`get(source, item_id)`: the picture of a listed hit, from the disk cache or the source.

    `fetchers` maps a source name to the SafeFetcher on that source's egress; `default_fetcher`
    serves the others (the search's own). A source with neither never has thumbnails.
    """

    def __init__(
        self,
        search: SearchService,
        cache: ThumbCache,
        *,
        default_fetcher: Any = None,
        fetchers: Mapping[str, Any] | None = None,
        resolvers: Mapping[str, Any] | None = None,
        concurrent: int = MAX_CONCURRENT,
        wait_seconds: float = WAIT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._search = search
        self._cache = cache
        self._default = default_fetcher
        self._fetchers = dict(fetchers or {})
        self._resolvers = dict(resolvers or {})
        self._slots = threading.BoundedSemaphore(concurrent)
        # The route runs `get` here, not in the loop's shared thread pool: a page of pictures that
        # waits for its four slots must not hold the threads that searches and logins need.
        self.executor = ThreadPoolExecutor(max_workers=concurrent + 2, thread_name_prefix="thumb")
        self._wait = wait_seconds
        self._clock = clock
        self._buckets: dict[str, TokenBucket] = {}
        self._buckets_lock = threading.Lock()
        self._sleep = sleep
        # The low-priority warmer (#142): one thread, and it waits while a browser request is
        # running, so the first picture the user sees is never held back by a prefetch.
        self._prewarm_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="thumb-prewarm"
        )
        self._prewarm_lock = threading.Lock()
        self._prewarm_queued: set[tuple[str, str]] = set()
        self._foreground = 0
        self._foreground_cond = threading.Condition()

    def close(self) -> None:
        self._prewarm_executor.shutdown(wait=False, cancel_futures=True)
        self.executor.shutdown(wait=False, cancel_futures=True)

    def sweep(self) -> int:
        """At start: delete expired pictures and keep the folder within its cap."""
        return self._cache.prune()

    def fetcher_for(self, source: str) -> Any:
        return self._fetchers.get(source, self._default)

    def has_fetcher(self, source: str) -> bool:
        return self.fetcher_for(source) is not None

    def _bucket(self, source: str) -> TokenBucket:
        with self._buckets_lock:
            bucket = self._buckets.get(source)
            if bucket is None:
                rate = self._search.spec(source).thumb_rate_limit_per_second
                bucket = self._buckets[source] = TokenBucket(
                    rate, max(1, int(rate)), clock=self._clock, sleep=self._sleep
                )
            return bucket

    def prewarm(self, source: str, item_ids: list[str]) -> None:
        """Fetch pictures of hits the page is about to show, in the background (#142).

        Only for the first ten hits of a source, only when the picture is not already cached, and
        at a lower priority than the browser: one warm thread waits until no `get` is running.
        Failures are silent (the browser request will try again in its own way)."""
        for item_id in item_ids:
            key = (source, item_id)
            with self._prewarm_lock:
                if key in self._prewarm_queued:
                    continue
                self._prewarm_queued.add(key)
            try:
                self._prewarm_executor.submit(self._prewarm_one, source, item_id)
            except RuntimeError:  # the cache is closing
                with self._prewarm_lock:
                    self._prewarm_queued.discard(key)

    def _prewarm_one(self, source: str, item_id: str) -> None:
        key = (source, item_id)
        try:
            deadline = self._clock() + self._wait
            with self._foreground_cond:
                while self._foreground > 0:
                    remaining = deadline - self._clock()
                    if remaining <= 0:
                        return
                    self._foreground_cond.wait(min(0.2, remaining))
            self._get(source, item_id)
        except (ThumbMiss, ThumbBusy):
            return
        except Exception:
            logger.warning("thumbnail prewarm failed", exc_info=True)
        finally:
            with self._prewarm_lock:
                self._prewarm_queued.discard(key)

    def get(self, source: str, item_id: str) -> Thumb:
        """Blocking (run it in a worker thread). Raises ThumbMiss or ThumbBusy."""
        with self._foreground_cond:
            self._foreground += 1
        try:
            return self._get(source, item_id)
        finally:
            with self._foreground_cond:
                self._foreground -= 1
                self._foreground_cond.notify_all()

    def _get(self, source: str, item_id: str) -> Thumb:
        try:
            spec = self._search.spec(source)
            validate_item_id(item_id)
        except (UnknownSource, InvalidItemId):
            raise ThumbMiss("unknown source or item id") from None
        if not spec.has_thumbnails or not self._search.serves_thumbnails(source):
            raise ThumbMiss("the source has no thumbnails")
        target = self._search.thumb_index.lookup(source, item_id)
        if target is None:
            raise ThumbMiss("the item is not in the recent results")
        cached = self._cache.get(source, item_id)
        if cached is not None:
            return cached
        deadline = self._clock() + self._wait
        url = target.url
        if not url and target.ref is not None:
            if spec.thumbnail_provider != target.ref.provider:
                raise ThumbMiss("the thumbnail provider does not belong to this source")
            resolver = self._resolvers.get(target.ref.provider)
            if resolver is None:
                raise ThumbMiss("no resolver for this source's thumbnail provider")
            resolve_deadline = min(deadline, self._clock() + RESOLVE_SECONDS)
            try:
                url = resolver.resolve(target.ref, resolve_deadline)
            except Exception:
                logger.warning("thumbnail resolver failed", exc_info=True)
                raise ThumbMiss("the provider failed unexpectedly") from None
            if not url:
                raise ThumbMiss("the provider has no poster")
        if not url or not usable_thumbnail_url(spec, url):
            raise ThumbMiss("the address is not on the source's thumbnail hosts")
        fetcher = self.fetcher_for(source)
        if fetcher is None:
            raise ThumbMiss("no fetcher for this source's egress")
        thumb = self._fetch(spec, fetcher, url, deadline=deadline)
        self._cache.put(source, item_id, thumb)
        return thumb

    def _fetch(self, spec, fetcher: Any, url: str, *, deadline: float | None = None) -> Thumb:
        if deadline is None:
            deadline = self._clock() + self._wait
        if not usable_thumbnail_url(spec, url):  # a resolver's answer is checked again
            raise ThumbMiss("the address is not on the source's thumbnail hosts")
        if not self._bucket(spec.name).acquire(deadline):
            raise ThumbBusy("the source is being asked for pictures too often")
        if not self._slots.acquire(timeout=max(0.0, deadline - self._clock())):
            raise ThumbBusy("too many pictures are being fetched")
        try:
            fetched = fetcher.fetch_bytes(
                url,
                kind="image",
                max_bytes=MAX_THUMB_BYTES,
                deadline_seconds=max(0.1, min(FETCH_SECONDS, deadline - self._clock())),
                require_https=True,
                allow_host=spec.allows_thumbnail_host,
                user_agent=spec.user_agent,
                # No credentials, ever, on a picture fetch; a source that may fetch from any host
                # (#136) follows at most three redirects, each hop checked again.
                **({"max_redirects": ANY_HOST_REDIRECTS} if spec.thumbnail_any_host else {}),
            )
        except FetchError as error:
            raise ThumbMiss(f"fetch refused ({error.kind}) for {safe_url(url)}") from None
        except Exception:
            logger.warning("thumbnail fetch crashed", exc_info=True)
            raise ThumbMiss("the fetch failed unexpectedly") from None
        finally:
            self._slots.release()
        kind = sniff_image(fetched.body)
        if kind is None:
            raise ThumbMiss(f"not a PNG, JPEG or WebP picture: {safe_url(url)}")
        return Thumb(fetched.body, kind[0])
