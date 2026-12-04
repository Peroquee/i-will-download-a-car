"""The tiles of a channel's popup (issue #150): every video of a YouTube channel, newest first, a
page at a time.

The listing is the one `ChannelLister` already does (#137): the flat list of a channel tab, with the
restricted yt-dlp, the proxy and the slots of every other lookup, plus yt-dlp's `approximate_date`
(YouTube's own "3 weeks ago" as a coarse `timestamp`), so no request is made per video. The Videos
tab has no Shorts and no streams; finished live streams are on the Streams tab. Shorts are never
shown, running and upcoming streams and premieres are not either (`video_filter.tile_skip_reason`).

* **Paged, cached.** A page is 24 tiles. The tiles of a channel and tab are kept for ten minutes and
  grown on demand (one listing asks for more entries than the last one), so scrolling does not list
  the channel again. At most `MAX_TILES` (1000) tiles of one channel are served. One listing at a
  time per channel and tab: a second request for the same channel waits and then finds the cache.
* **The channel id is the server's.** The page names a channel by a subscription it follows or by a
  hit of a recent search (`channel_tiles_api`); it never sends a channel id.
* **Pictures** only through the thumbnail service: each tile becomes a `youtube` search result whose
  picture address is rebuilt from the validated video id (the same address the search uses) and is
  put into the thumbnail index of the search service, nothing else.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from .channel_videos import TABS, ChannelLister, TileEntry
from .search.service import TtlMap

PAGE_SIZE = 24
MAX_TILES = 1000
MAX_RAW = 1500  # the most entries one listing asks yt-dlp for
FIRST_RAW = 48
RAW_SLACK = 24
CACHE_SECONDS = 600.0
CACHE_ENTRIES = 200


@dataclass
class _Cached:
    tiles: list[TileEntry]
    asked: int
    complete: bool
    available: bool
    at: float
    title: str = ""  # a playlist's title and owner (#156)
    owner: str = ""


@dataclass(frozen=True)
class TilePage:
    tiles: list[TileEntry]
    more: bool
    available: bool = True
    title: str = ""
    owner: str = ""


class ChannelTiles:
    """`page(channel_id, tab, offset, limit)`: tiles from the cache or one more listing.

    The playlist popup (#156) uses the same class with `PlaylistTileLister` in place of the
    channel lister: its "channel id" is a playlist id and its one "tab" is `videos`."""

    def __init__(
        self,
        lister: ChannelLister | PlaylistTileLister,
        *,
        clock: Callable[[], float] = time.monotonic,
        seconds: float = CACHE_SECONDS,
        entries: int = CACHE_ENTRIES,
    ):
        self._lister = lister
        self._clock = clock
        self._seconds = seconds
        self._entries = entries
        self._cache: OrderedDict[tuple[str, str], _Cached] = OrderedDict()
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._guard = threading.Lock()
        # the channels an address on the input page resolved to (#150): (kind, value) -> (id, name)
        self.resolved = TtlMap(CACHE_ENTRIES, seconds, clock=clock)

    def _lock(self, key: tuple[str, str]) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def _fresh(self, key: tuple[str, str]) -> _Cached | None:
        with self._guard:
            entry = self._cache.get(key)
            if entry is None:
                return None
            if self._clock() - entry.at > self._seconds:
                del self._cache[key]
                return None
            self._cache.move_to_end(key)
            return entry

    def _store(self, key: tuple[str, str], entry: _Cached) -> None:
        with self._guard:
            self._cache[key] = entry
            self._cache.move_to_end(key)
            while len(self._cache) > self._entries:
                old, _ = self._cache.popitem(last=False)
                self._locks.pop(old, None)

    def known(self, channel_id: str, tab: str = "videos") -> tuple[str, str] | None:
        """The (title, owner) of a listing that is still in the cache, else None: what the server
        itself saw, for the row of a playlist (#156)."""
        entry = self._fresh((channel_id, tab))
        return (entry.title, entry.owner) if entry is not None else None

    def page(self, channel_id: str, tab: str, offset: int, limit: int) -> TilePage:
        """The tiles `offset` .. `offset + limit` of a channel's tab. Raises ProbeError (a bot
        check, the network, an unknown channel); a tab the channel does not have is
        `available=False`, no error."""
        if tab not in TABS:
            raise ValueError(f"unknown tab {tab!r}")
        offset = max(0, offset)
        limit = max(1, min(limit, PAGE_SIZE * 2))
        key = (channel_id, tab)
        need = min(offset + limit, MAX_TILES)
        with self._lock(key):
            entry = self._fresh(key)
            while entry is None or (
                entry.available
                and not entry.complete
                and len(entry.tiles) < need
                and entry.asked < MAX_RAW
            ):
                asked = min(
                    MAX_RAW,
                    max(need + RAW_SLACK, FIRST_RAW, (entry.asked * 2) if entry else 0),
                )
                listing = self._lister.list_tiles(channel_id, tab, asked)
                entry = _Cached(
                    listing.tiles,
                    asked,
                    listing.complete or asked >= MAX_RAW,
                    listing.available,
                    self._clock(),
                    listing.title,
                    listing.owner,
                )
                self._store(key, entry)
                if not listing.available:
                    break
        tiles = entry.tiles[:MAX_TILES]
        shown = tiles[offset : offset + limit]
        more = offset + limit < len(tiles) or (
            not entry.complete and offset + limit < MAX_TILES and entry.available
        )
        return TilePage(shown, more, entry.available, entry.title, entry.owner)


class PlaylistTileLister:
    """The `list_tiles(id, tab, limit)` face of a playlist listing (#156), so `ChannelTiles` can
    page, cache and lock a playlist exactly like a channel's tab. A playlist has no tabs."""

    def __init__(self, lister: ChannelLister):
        self._lister = lister

    def list_tiles(self, playlist_id: str, tab: str, limit: int):
        return self._lister.list_playlist_tiles(playlist_id, limit)
