"""YouTube as a search source (issue #94, overview #86).

The source is **off by default** (the owner's decision, #86): an admin switches it on in the
search settings. Once on, a query goes to YouTube through yt-dlp's `ytsearch` pseudo-address
(`ytsearch25:<query>`) with `download=False, process=False` and the flat playlist mode of
`ytp.channel_videos.ChannelLister`:

* `extract_flat: "in_playlist"` — one search request, no per-video extraction (that happens
  only when a hit is downloaded);
* the proxy from `YTDLP_PROXY` and the same short socket timeout as the other yt-dlp lookups;
* `allowed_extractors` restricted to exactly the YouTube and YouTube-search extractors of the
  pinned yt-dlp (`yt-dlp==2026.10.26`, see `ALLOWED_EXTRACTORS`).

`allowed_extractors` is matched with `fullmatch` against extractor names, so the two names are
`youtube` (`YoutubeIE`) and `youtube:search` (`YoutubeSearchIE`). Neither the tab, playlist nor
the generic extractor can take part.

Only ids that match `ytp.youtube.VIDEO_ID` are kept. The hit's `page_url` is rebuilt from that id
(`https://www.youtube.com/watch?v=<id>`); the extractor's own URL is ignored, so a malicious flat
entry cannot smuggle in another host. `resolve()` rebuilds the same address from the id and needs
no network; the download itself goes through the existing YouTube job handoff.

Failures from yt-dlp become `SourceError` with the messages of `ytp.youtube.classify` (the bot
check through the VPN is the important one). The query is never logged: a crashing extractor is
logged by exception type only.
"""

from __future__ import annotations

import itertools
import logging
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ... import __version__
from ...metadata import sanitize_name
from ...youtube import VIDEO_ID, ProbeError, _clean, classify, ydl_options
from ..base import (
    DownloadPlan,
    InvalidItemId,
    SearchList,
    SearchResult,
    SourceError,
    SourceSpec,
    clean_description,
    validate_item_id,
)

if TYPE_CHECKING:  # no import at runtime: `ytp.search.__init__` imports this module
    from .. import AdapterContext

logger = logging.getLogger(__name__)

# The pinned yt-dlp (2026.10.26) calls these extractors `youtube` (YoutubeIE) and `youtube:search`
# (YoutubeSearchIE). `allowed_extractors` fullmatches the regex, so both are exact names.
ALLOWED_EXTRACTORS = ("youtube", "youtube:search")
SEARCH_LIMIT = 100  # `ytsearchN` takes at most this many: the source's cap (#102)
SOCKET_TIMEOUT = 10.0  # one read, like the probe's and the channel lister's default
MAX_REMEMBERED_TITLES = 500

SPEC = SourceSpec(
    name="youtube",
    label="YouTube",
    homepage="https://www.youtube.com/",
    api_docs="https://github.com/yt-dlp/yt-dlp#youtube-search",
    legal_basis=(
        "Public YouTube videos under the standard YouTube licence; the search only discovers "
        "videos and the download uses the same yt-dlp path as a link the user pastes."
    ),
    terms_url="https://www.youtube.com/t/terms",
    rate_limit_per_second=1.0,
    burst=1,
    user_agent=(
        f"youtube-premium/{__version__} "
        "(+https://github.com/Peroquee/i-will-download-a-car; YouTube search)"
    ),
    allowed_hosts=("youtube.com", "youtu.be"),
    kinds=("youtube",),
    default_target="video",
    enabled_by_default=False,
    max_hits=SEARCH_LIMIT,  # yt-dlp's ytsearchN is one long list, not pages: 100 at most
    thumbnail_hosts=("i.ytimg.com",),  # #135: YouTube's picture host, nothing else
    # #142: Google's image CDN answers in about 0.2 s and allows this rate; the Archive and
    # LibriVox keep their lower two per second. Only the picture bucket changes, never search.
    thumb_rate_limit_per_second=10.0,
)


def search_options(proxy: str, socket_timeout: float) -> dict[str, Any]:
    """The yt-dlp options for a flat search (also used to pin them in the tests).

    Built on `ytp.youtube.ydl_options`, which is what `ChannelLister` uses too: quiet, no config
    or cache, the proxy and the short socket timeout. The two differences are the flat playlist
    mode and the extractor allow-list (YouTube and its search extractor only).
    """
    return ydl_options(proxy, socket_timeout) | {
        "extract_flat": "in_playlist",
        "noplaylist": False,
        "allowed_extractors": list(ALLOWED_EXTRACTORS),
        # The source's honest User-Agent (the shared fetcher's UA is not used by yt-dlp).
        "useragent": SPEC.user_agent,
    }


def search_with_ytdlp(url: str, options: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    """The flat entries of one yt-dlp search (`ytsearch25:...`), never a single video.

    yt-dlp is imported late (only a real search needs it). A `DownloadError` is turned into a
    `ProbeError` by the existing classifier, so the bot check keeps its wording.
    """
    import yt_dlp

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False, process=False)
        if not isinstance(info, dict):
            raise ProbeError("unknown", "YouTube returned no answer for this search.")
        entries = info.get("entries")
        if entries is None:
            return []
        # The flat entries may be a lazy generator (a continuation request happens while it is
        # consumed), so the classification also wraps the iteration.
        return [entry for entry in itertools.islice(entries, limit) if isinstance(entry, dict)]
    except yt_dlp.utils.DownloadError as exc:
        raise classify(str(exc)) from exc


class YoutubeSearch:
    """`search()` asks YouTube through yt-dlp; `resolve()` needs no network at all."""

    spec = SPEC

    def __init__(
        self,
        context: AdapterContext | None = None,
        *,
        proxy: str | None = None,
        socket_timeout: float = SOCKET_TIMEOUT,
        extract: Callable[[str, dict[str, Any], int], list[dict[str, Any]]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        settings = getattr(context, "settings", None)
        self._proxy = (getattr(settings, "ytdlp_proxy", "") if proxy is None else proxy) or ""
        self._socket_timeout = socket_timeout
        # None: yt-dlp, looked up when used, so a test can replace it.
        self._extract = extract
        self._clock = clock
        # The title of the last search, for `resolve()`: id -> display title (bounded).
        self._titles: OrderedDict[str, str] = OrderedDict()
        self._titles_lock = threading.Lock()

    def __repr__(self) -> str:
        return f"YoutubeSearch(proxy={'set' if self._proxy else 'none'})"

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        """The page of `limit` videos from `offset`. yt-dlp has no paging: `ytsearchN` gives the
        first N, so page two asks for `offset + limit` and keeps the tail (at most 100 in all)."""
        start = max(0, int(offset))
        want = max(0, min(int(limit), SEARCH_LIMIT - start))
        if not want:
            return SearchList(more=False)
        total = start + want
        left = deadline - self._clock()
        if left <= 0:
            raise SourceError("YouTube did not answer in time")
        options = search_options(self._proxy, max(0.1, min(self._socket_timeout, left)))
        url = f"ytsearch{total}:{query}"
        try:
            raw = (self._extract or search_with_ytdlp)(url, options, total)
        except ProbeError as exc:
            raise SourceError(exc.message) from None
        except Exception as exc:  # a bug or an odd yt-dlp failure: never leak query or traceback
            logger.error("YouTube search failed", extra={"error": type(exc).__name__})
            raise SourceError("YouTube search failed unexpectedly") from None
        page = raw[start:total]
        results = SearchList(self._to_results(page, want))
        # A full list means yt-dlp may have more; the source's own cap is applied by the service.
        results.more = len(raw) >= total
        self._remember(results)
        return results

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        video_id = validate_item_id(item_id)
        if not VIDEO_ID.fullmatch(video_id):
            raise InvalidItemId("not a YouTube video id")
        with self._titles_lock:
            title = self._titles.get(video_id, video_id)
        return DownloadPlan(
            kind="youtube",
            url=f"https://www.youtube.com/watch?v={video_id}",
            title=sanitize_name(title, video_id),
            extension_hint="mp4",
        )

    @staticmethod
    def _to_results(raw: list[dict[str, Any]], limit: int) -> list[SearchResult]:
        results: list[SearchResult] = []
        for entry in itertools.islice(raw, limit):
            if not isinstance(entry, dict):
                continue
            video_id = entry.get("id")
            if not isinstance(video_id, str) or not VIDEO_ID.fullmatch(video_id):
                continue
            title = _clean(entry.get("title"))
            channel = _clean(entry.get("channel") or entry.get("uploader"))
            duration = entry.get("duration")
            duration_s = (
                int(duration)
                if isinstance(duration, (int, float))
                and not isinstance(duration, bool)
                and math.isfinite(duration)
                and duration > 0
                else None
            )
            # The metadata form validates a Name (<=200 characters, no slash/control characters).
            metadata: dict[str, Any] = {}
            if channel:
                metadata["channel"] = sanitize_name(channel, "YouTube")
            if title:
                metadata["title"] = sanitize_name(title, video_id)
            results.append(
                SearchResult(
                    source=SPEC.name,
                    item_id=video_id,
                    title=title or video_id,
                    # Rebuilt from the id: the extractor's own URL is never trusted.
                    page_url=f"https://www.youtube.com/watch?v={video_id}",
                    # Rebuilt from the id too: 320 x 180, 16:9 without bars (#135).
                    thumbnail_url=f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
                    description=_description(entry.get("description")),
                    # Checked against the channel-id shape by the service (#136): "Subscribe to
                    # channel" is offered only for a real id.
                    channel_id=entry["channel_id"]
                    if isinstance(entry.get("channel_id"), str)
                    else "",
                    duration_s=duration_s,
                    kind="youtube",
                    suggested_target="video",
                    suggested_metadata=metadata,
                )
            )
        return results

    def _remember(self, results: list[SearchResult]) -> None:
        with self._titles_lock:
            for result in results:
                title = result.suggested_metadata.get("title")
                if title:
                    self._titles[result.item_id] = title
                    self._titles.move_to_end(result.item_id)
            while len(self._titles) > MAX_REMEMBERED_TITLES:
                self._titles.popitem(last=False)


def _description(value: object) -> str:
    """A flat search entry has a description only sometimes; plain text, one line."""
    return clean_description(value[:20000]) if isinstance(value, str) else ""


def make_adapter(context: AdapterContext) -> YoutubeSearch:
    """The registry factory: the service hands it the shared settings and SafeFetcher."""
    return YoutubeSearch(context)
