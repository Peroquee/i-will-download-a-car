"""The Podcast Index as a search source for podcasts (issue #136, overview #86).

The Podcast Index (podcastindex.org) is an open directory of public podcast feeds. Only its JSON
API is used, never its HTML pages:

* search: `GET https://api.podcastindex.org/api/1.0/search/byterm?q=...&max=N` (shows);
* episodes: `GET https://api.podcastindex.org/api/1.0/episodes/byfeedid?id=...&max=N&fulltext`.

**A hit is a show, not an episode** (kind `podcast`). It is subscribed, or one of its episodes is
downloaded, through the app's own podcast flow, which reads the show's feed itself; `resolve()`
therefore never makes a `DownloadPlan`. The feed address and the Podcast Index ids stay on the
server (`SearchResult.feed_url`); the page only learns that the hit can be subscribed.

**The key.** The API wants an application key and secret that the owner registered; they are set
in .env (`PODCASTINDEX_API_KEY`, `PODCASTINDEX_API_SECRET`) and live in `Settings` with
`repr=False`. Without them the source is listed as unavailable ("API key missing"), never asked
and never an error. Every request carries `X-Auth-Date` (the time in seconds), `X-Auth-Key` and
`Authorization` (the SHA-1 of key + secret + date). These headers are handed to `SafeFetcher` as
`extra_headers` bound to the exact host `api.podcastindex.org` over https: any other host, a
redirect included, gets none of them, and nothing here logs them.

The directory only pages by a larger `max` (there is no offset): page two asks for `offset + limit`
results and keeps the tail, at most 100 (`max_hits`). Every field of an answer is untrusted: text
is cut and cleaned, markup in a description is stripped, an address that is not http(s) is dropped,
and a show marked dead is not a hit.
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from ... import __version__
from ...metadata import sanitize_name
from ..base import (
    EpisodeList,
    EpisodeResult,
    InvalidItemId,
    SearchList,
    SearchResult,
    SourceError,
    SourceSpec,
    clean_description,
)
from . import _fields
from ._http import get_json

if TYPE_CHECKING:  # no import at runtime: `ytp.search.__init__` imports this module
    from .. import AdapterContext

NAME = "podcastindex"
LABEL = "Podcast Index"
HOMEPAGE = "https://podcastindex.org"
API_DOCS = "https://podcastindex-org.github.io/docs-api/"
TERMS_URL = "https://podcastindex-org.github.io/docs-api/"
API_HOST = "api.podcastindex.org"
API_URL = f"https://{API_HOST}/api/1.0/"
USER_AGENT = (
    f"youtube-premium/{__version__} (+https://github.com/Peroquee/i-will-download-a-car; "
    "Podcast Index search)"
)

SEARCH_LIMIT = 100  # the source's cap: `max` has no offset, so a page asks for everything before it
MAX_TITLE = 300
MAX_AUTHOR = 200
MAX_TEXT_RAW = 20000
MAX_GUID = 500
MAX_URL = 2000
FEED_ID = re.compile(r"[0-9]{1,12}")
EPISODE_ID = re.compile(r"([0-9]{1,12}):([0-9]{1,15})")

SPEC = SourceSpec(
    name=NAME,
    label=LABEL,
    homepage=HOMEPAGE,
    api_docs=API_DOCS,
    legal_basis=(
        "The Podcast Index is an open directory of public podcast feeds. The search only finds "
        "shows and lists their episodes; subscribing and downloading use the show's own public "
        "feed through the app's podcast flow, and no login, paywall or access control is bypassed."
    ),
    terms_url=TERMS_URL,
    rate_limit_per_second=1.0,
    burst=2,
    user_agent=USER_AGENT,
    # The directory's own pages (the "At the source" link). Episodes are never fetched from here:
    # they come from the show's feed, which the podcast flow checks like any feed.
    allowed_hosts=("podcastindex.org",),
    kinds=("podcast",),
    default_target="podcast",
    max_hits=SEARCH_LIMIT,
    # A show's artwork lives on the show's own host: see SourceSpec.thumbnail_any_host.
    thumbnail_any_host=True,
)


def unavailable(settings: Any) -> str | None:
    """ "api_key_missing" while the owner has not set both credentials in .env (never an error)."""
    return None if getattr(settings, "podcastindex_configured", False) else "api_key_missing"


def search_url(query: str, count: int) -> str:
    return f"{API_URL}search/byterm?{urlencode({'q': query, 'max': count})}"


def episodes_url(feed_id: str, count: int) -> str:
    return f"{API_URL}episodes/byfeedid?{urlencode({'id': feed_id, 'max': count})}&fulltext"


def auth_headers(key: str, secret: str, now: float) -> dict[str, str]:
    """The three headers of the API: the time (seconds), the key and SHA-1(key + secret + time)."""
    stamp = str(int(now))
    digest = hashlib.sha1(f"{key}{secret}{stamp}".encode(), usedforsecurity=False).hexdigest()
    return {"X-Auth-Date": stamp, "X-Auth-Key": key, "Authorization": digest}


def _int(value: object, *, high: int = 10**13) -> int | None:
    """A whole number from the answer (a number or digits), or None; never raises."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, str) and value.strip().isdigit() and len(value.strip()) <= 15:
        value = int(value.strip())
    if isinstance(value, int) and 0 < value <= high:
        return value
    return None


def _url(value: object) -> str:
    """An http(s) address without spaces, or "" (the feed check and the fetch judge the rest)."""
    text = _fields.text(value, MAX_URL)
    if not text or not text.lower().startswith(("http://", "https://")) or " " in text:
        return ""
    return text


def _picture(value: object) -> str:
    """A picture address, upgraded to https (the thumbnail fetch is https only); "" if none."""
    text = _url(value)
    if text.lower().startswith("http://"):
        return "https://" + text[len("http://") :]
    return text


def _description(value: object) -> str:
    return clean_description(value[:MAX_TEXT_RAW]) if isinstance(value, str) else ""


def _show(feed: object) -> SearchResult | None:
    """One feed of a search answer as a hit, or None when it cannot be shown."""
    if not isinstance(feed, dict) or feed.get("dead") in (1, True, "1"):
        return None
    feed_id = _int(feed.get("id"))
    title = _fields.text(feed.get("title"), MAX_TITLE)
    if feed_id is None or not title:
        return None
    author = _fields.text(feed.get("author"), MAX_AUTHOR) or _fields.text(
        feed.get("ownerName"), MAX_AUTHOR
    )
    metadata: dict[str, Any] = {"title": sanitize_name(title, str(feed_id))}
    if author:
        metadata["author"] = sanitize_name(author, "")
    return SearchResult(
        source=NAME,
        item_id=str(feed_id),
        title=title,
        page_url=f"{HOMEPAGE}/podcast/{feed_id}",
        kind="podcast",
        suggested_target="podcast",
        suggested_metadata=metadata,
        published=_int(feed.get("newestItemPubdate")) or _int(feed.get("lastUpdateTime")),
        thumbnail_url=_picture(feed.get("artwork")) or _picture(feed.get("image")),
        description=_description(feed.get("description")),
        feed_url=_url(feed.get("url")),
        episode_count=_int(feed.get("episodeCount"), high=10**7),
    )


def parse_search(payload: object, limit: int) -> list[SearchResult]:
    """The feeds of a `search/byterm` answer, at most `limit`; bad ones are skipped."""
    if limit <= 0 or not isinstance(payload, dict):
        return []
    feeds = payload.get("feeds")
    if not isinstance(feeds, list):
        return []
    hits: list[SearchResult] = []
    for feed in feeds:
        if len(hits) >= limit:
            break
        hit = _show(feed)
        if hit is not None:
            hits.append(hit)
    return hits


def _episode(source_id: str, item: object) -> EpisodeResult | None:
    if not isinstance(item, dict):
        return None
    episode_id = _int(item.get("id"), high=10**15)
    title = _fields.text(item.get("title"), MAX_TITLE)
    # Longer than the feed key's 500 characters is cut, as the app cuts it (`parse_podcast`).
    guid = item["guid"].strip()[:MAX_GUID] if isinstance(item.get("guid"), str) else ""
    enclosure = _url(item.get("enclosureUrl"))
    if episode_id is None or not title or not (guid or enclosure):
        return None
    return EpisodeResult(
        source=NAME,
        item_id=f"{source_id}:{episode_id}",
        title=title,
        guid=guid,
        enclosure_url=enclosure,
        published=_int(item.get("datePublished")),
        duration_s=_int(item.get("duration"), high=10**6),
        size_bytes=_int(item.get("enclosureLength"), high=10**12),
        description=_description(item.get("description")),
        # its own picture, else the show's (the answer carries it as `feedImage`)
        thumbnail_url=_picture(item.get("image")) or _picture(item.get("feedImage")),
    )


def parse_episodes(payload: object, feed_id: str) -> list[EpisodeResult]:
    """The items of an `episodes/byfeedid` answer, newest first (as sent); bad ones are skipped."""
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return []
    items = [_episode(feed_id, item) for item in payload["items"]]
    return [item for item in items if item is not None]


class PodcastIndexAdapter:
    """The `SourceAdapter` and `EpisodeSource` for `ytp.search.REGISTRY`."""

    spec = SPEC

    def __init__(self, context: AdapterContext, *, clock: Callable[[], float] = time.time) -> None:
        settings = context.settings
        self._fetcher = context.fetcher
        # Held here only to sign requests; never part of a repr, a log line or an error.
        self._key = getattr(settings, "podcastindex_api_key", "")
        self._secret = getattr(settings, "podcastindex_api_secret", "")
        self._clock = clock

    def __repr__(self) -> str:
        return "PodcastIndexAdapter()"

    def _get(self, url: str, deadline: float) -> Any:
        if not (self._key and self._secret):
            raise SourceError("the Podcast Index API key is missing")
        try:
            return get_json(
                self._fetcher,
                url,
                user_agent=USER_AGENT,
                deadline=deadline,
                extra_headers=auth_headers(self._key, self._secret, self._clock()),
                extra_headers_host=API_HOST,
            )
        except SourceError as error:
            if "HTTP 401" in str(error) or "HTTP 403" in str(error):
                raise SourceError("the Podcast Index refused the API key") from None
            raise

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        start = max(0, int(offset))
        want = max(0, min(int(limit), SEARCH_LIMIT - start))
        if not want:
            return SearchList(more=False)
        asked = start + want
        payload = self._get(search_url(query, asked), deadline)
        hits = parse_search(payload, asked)
        page = SearchList(hits[start : start + want])
        # The directory answers at most what was asked: a full answer may be followed by more.
        feeds = payload.get("feeds") if isinstance(payload, dict) else None
        returned = len(feeds) if isinstance(feeds, list) else 0
        page.more = returned >= asked and asked < SEARCH_LIMIT
        return page

    def episodes(self, item_id: str, offset: int, limit: int, deadline: float) -> EpisodeList:
        if not isinstance(item_id, str) or not FEED_ID.fullmatch(item_id):
            raise InvalidItemId("this Podcast Index id has the wrong shape")
        start = max(0, int(offset))
        asked = start + max(0, int(limit))
        payload = self._get(episodes_url(item_id, asked), deadline)
        every = parse_episodes(payload, item_id)
        found = EpisodeList(every[start:asked])
        items = payload.get("items") if isinstance(payload, dict) else None
        raw = len(items) if isinstance(items, list) else 0
        found.more = raw >= asked
        return found

    def resolve(self, item_id: str, deadline: float):
        # A podcast is subscribed, an episode is downloaded through the podcast flow (it reads the
        # show's feed itself): there is no single file and so no plan.
        raise InvalidItemId("a podcast is subscribed or downloaded episode by episode")


def build(context: AdapterContext) -> PodcastIndexAdapter:
    return PodcastIndexAdapter(context)
