"""MediathekView as a search source (issue #93, overview #86).

MediathekView indexes the programmes the German-language public broadcasters offer in their
media libraries (ARD, ZDF, MDR, NDR, WDR, BR, PHOENIX, SR, and also ORF and SRF) and exposes them
through MediathekViewWeb. This adapter asks that API only; it never reads the site's HTML.

**Legal basis (accepted by the owner).** The hits are freely offered programmes of the public
broadcasters. A private copy for personal use is allowed under § 53 UrhG, and the file goes only
to the owner's private Jellyfin server. `SPEC.legal_basis` carries that note.

**Paging (#102).** `search(query, limit, deadline, offset)` asks the API for `limit` (at most
`PAGE_SIZE`, 50) hits from `offset`, newest first. `result.queryInfo.totalResults` says how many
hits the whole query has, so `SearchList.more` is exact; without it a full page means "maybe".

**Fairness.** There are no published API terms. The adapter therefore limits itself: `SPEC` says
one request per second (`burst=1`), and the service's result cache holds a (source, query) answer
for ten minutes (`ytp.search.service.CACHE_SECONDS`). All HTTP goes through the shared
`SafeFetcher`, via `post_json` (the API wants the JSON body as `Content-Type: text/plain`).

**Downloading.** A search result carries `url_video_hd`, `url_video` and `url_video_low`; the plan
prefers the HD address, then `url_video`, then the low one. The address must be https, carry no
login, not name a stream playlist or a web page, and its host must be on `SPEC.allowed_hosts`.
That list is derived from recorded and current real answers and names only the download CDNs of
the broadcasters this adapter is reviewed for. A host that is not on it is refused with a
readable message (naming the host) and logged, so the list can be extended by a reviewed merge
request; the hit itself is still shown.

**Resolving an item id.** The API has no lookup by id. `resolve()` therefore reads a bounded,
ten-minute cache of the items the adapter's last searches returned (`_RecentItems`, at most
`CACHE_ENTRIES` entries). If the entry is gone (a restart, or more than ten minutes later), the
user searches again. The id is validated before it is used: the API's ids are base64-like
(`A-Za-z0-9+/=_-`), and an item without one gets a stable `mv-<sha256 prefix>` key derived from
its channel, topic, title and timestamp.

**Target.** The owner's rule: a hit whose `topic` differs from its `title` is an episode of a
series (series title = `topic`, episode title = the result's title), everything else is a movie.
`suggested_metadata` carries the title for the chosen target and the year from `timestamp`. The
API has no season or episode field, so the numbers are read from the title where it says them
(`episode_numbers()`: `S01E03`, `S05/E02`, `Staffel 2, Folge 5`, `Folge 3`, `Teil 3`, `(3/8)`);
a title that says nothing gets none, and none is invented. The hit also carries `published`, the
broadcast time in seconds, so the page can number several unnumbered episodes in broadcast order.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ... import __version__
from ...metadata import sanitize_name
from ..base import (
    DownloadPlan,
    InvalidItemId,
    SearchList,
    SearchResult,
    SourceError,
    SourceSpec,
    clean_description,
    validate_item_id,
    validate_query,
)
from . import _fields
from ._http import post_json

if TYPE_CHECKING:
    from .. import AdapterContext

logger = logging.getLogger(__name__)

API_URL = "https://mediathekviewweb.de/api/query"
REPO_URL = "https://github.com/Peroquee/i-will-download-a-car"
PAGE_SIZE = 50  # one page of the API (the owner's #102 decision); the service asks for whole pages
CACHE_ENTRIES = 1000  # bounded: enough for many searches, never grows without limit
CACHE_SECONDS = 600.0  # the same ten minutes as the service's result cache
MAX_ID_LENGTH = 200
PROGRAMME_DESCRIPTION = 1000  # characters of a description kept for a subscription's .nfo (#154)

# The API's ids are base64 (they may contain +, / and =). A derived id is `mv-` + hex.
_ITEM_ID = re.compile(r"[A-Za-z0-9+/=_-]{8,200}")
# Episode numbers in a title, most specific first (see `episode_numbers`). A number is at most
# three digits (a season at most four, "Staffel 2026" exists) and never part of a longer number.
_NOT_ALNUM_BEFORE = r"(?<![0-9A-Za-zÄÖÜäöüß])"
_NOT_ALNUM_AFTER = r"(?![0-9A-Za-zÄÖÜäöüß])"
_SEASON_EPISODE_TAG = re.compile(
    _NOT_ALNUM_BEFORE + r"S(\d{1,4})\s*[/.-]?\s*E(\d{1,3})" + _NOT_ALNUM_AFTER, re.IGNORECASE
)
_SEASON_AND_EPISODE_WORDS = re.compile(
    _NOT_ALNUM_BEFORE
    + r"Staffel\s*(\d{1,4})\s*[,;:\u2013-]?\s*Folge\s*(\d{1,3})"
    + _NOT_ALNUM_AFTER,
    re.IGNORECASE,
)
_EPISODE_WORD = re.compile(
    _NOT_ALNUM_BEFORE + r"(?:Folge|Teil)\s*(\d{1,3})" + _NOT_ALNUM_AFTER, re.IGNORECASE
)
_EPISODE_OF_TOTAL = re.compile(r"\(\s*(\d{1,3})\s*/\s*(\d{1,3})\s*\)")
_STREAM_SUFFIXES = (".m3u8", ".m3u", ".mpd", ".ism")
_PAGE_SUFFIXES = (".html", ".htm", ".xhtml", ".php", ".asp", ".aspx")
_EXTENSIONS = frozenset(
    {
        "mp4",
        "m4v",
        "mkv",
        "webm",
        "mov",
        "mp3",
        "m4a",
        "aac",
        "ogg",
        "ogv",
        "opus",
        "flac",
        "wav",
    }
)

SPEC = SourceSpec(
    name="mediathekview",
    label="MediathekView",
    homepage="https://mediathekviewweb.de",
    # The API is the one MediathekViewWeb itself uses; its server source documents the route.
    api_docs="https://github.com/mediathekview/mediathekviewweb/blob/master/server/app.ts",
    legal_basis=(
        "Freely offered programmes of the German-language public broadcasters; a private copy "
        "for personal use under § 53 UrhG, filed only on the owner's private Jellyfin server."
    ),
    # There are no published API terms; the homepage is where the project presents itself.
    terms_url="https://mediathekviewweb.de",
    rate_limit_per_second=1.0,
    burst=1,  # one request at a time, one per second (the adapter's self-limitation)
    user_agent=f"youtube-premium/{__version__} (+{REPO_URL})",
    # The download gate, derived from the recorded video URLs. Page-only hosts (ardmediathek.de,
    # phoenix.de, sr-mediathek.de, zdfheute.de) are deliberately absent: `allowed_hosts` is what
    # a download may come from, not what a hit may link to. Keep the list minimal; a host outside
    # it is refused at resolve time so the list grows only by review.
    allowed_hosts=(
        "daserste.de",  # Das Erste's own video CDN (ctv-videos.daserste.de)
        "ard-mcdn.de",  # ARD stations' progressive CDN (mdr-, ndr-, swr-, tagesschau-…)
        "br.de",  # Bayerischer Rundfunk's CDN (cdn-storage.br.de)
        "zdf.de",  # ZDF's own CDN
        # The exact Akamai hostnames seen in recorded and current real answers. The apex
        # akamaihd.net would allow every Akamai customer's subdomain; keep the list minimal.
        "nrodlzdf-a.akamaihd.net",
        "rbprogressivedl-a.akamaihd.net",  # Radio Bremen's progressive download host (#132)
        "rodlzdf-a.akamaihd.net",
        "srstorage01-a.akamaihd.net",
        "wdrmedien-a.akamaihd.net",  # WDR's own media CDN (seen in a real answer, #132)
    ),
    kinds=("direct",),
    default_target="movies",
)


@dataclass(frozen=True)
class _Item:
    """One usable search hit, kept so `resolve()` can find its addresses again by id."""

    item_id: str
    title: str
    topic: str
    page_url: str
    url_hd: str
    url: str
    url_low: str
    size_bytes: int | None
    duration_s: int | None
    year: int | None
    published: int | None = None  # the broadcast time in seconds since the epoch
    channel: str = ""  # the broadcaster (#154: a subscription is a programme on a broadcaster)

    def as_result(self) -> SearchResult:
        series = bool(self.topic) and _fold(self.topic) != _fold(self.title)
        # The metadata form validates a Name (<=200 chars, no slash/control characters); the
        # display title stays as the API sent it.
        metadata: dict[str, Any] = {
            "title": sanitize_name(self.topic if series else self.title, "download")
        }
        if self.year is not None:
            metadata["year"] = self.year
        season, episode = episode_numbers(self.title)
        if episode is not None:
            metadata["season"] = season
            metadata["episode"] = episode
        return SearchResult(
            source=SPEC.name,
            item_id=self.item_id,
            title=self.title,
            page_url=self.page_url,
            size_bytes=self.size_bytes,
            duration_s=self.duration_s,
            kind="direct",
            suggested_target="series" if series else "movies",
            suggested_metadata=metadata,
            published=self.published,
            # an episode of a programme can be subscribed (#154)
            programme=self.topic if series else "",
            broadcaster=self.channel if series else "",
        )


@dataclass(frozen=True)
class ProgrammeItem:
    """One API item of a programme with everything a subscription needs (#154): the broadcaster,
    the description and every address. Server-side only; nothing here is shown to the page."""

    api_id: str
    channel: str
    topic: str
    title: str
    description: str
    published: int | None  # seconds since the epoch (the broadcast time)
    duration_s: int | None
    url_hd: str
    url: str
    url_low: str
    page_url: str = ""
    size_bytes: int | None = None

    def as_payload(self) -> dict[str, object]:
        """What a back-catalogue run keeps to queue the item later (JSON-able)."""
        return {
            "api_id": self.api_id,
            "channel": self.channel,
            "topic": self.topic,
            "title": self.title,
            "description": self.description,
            "published": self.published,
            "duration_s": self.duration_s,
            "url_hd": self.url_hd,
            "url": self.url,
            "url_low": self.url_low,
            "page_url": self.page_url,
            "size_bytes": self.size_bytes,
        }

    @classmethod
    def from_payload(cls, raw: object) -> ProgrammeItem | None:
        """The item back from `as_payload` text or dict; None for anything unreadable."""
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                return None
        if not isinstance(raw, Mapping):
            return None

        def text(key: str) -> str:
            value = raw.get(key)
            return value if isinstance(value, str) else ""

        def number(key: str) -> int | None:
            value = raw.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        if not text("api_id") or not text("title"):
            return None
        return cls(
            api_id=text("api_id"),
            channel=text("channel"),
            topic=text("topic"),
            title=text("title"),
            description=text("description"),
            published=number("published"),
            duration_s=number("duration_s"),
            url_hd=text("url_hd"),
            url=text("url"),
            url_low=text("url_low"),
            page_url=text("page_url"),
            size_bytes=number("size_bytes"),
        )


@dataclass(frozen=True)
class ProgrammePage:
    """One page of a programme's listing: the usable items, the API's hit count for the whole
    query, and how many raw hits the page held (usable or not)."""

    items: tuple[ProgrammeItem, ...]
    total: int | None
    raw_count: int


class _RecentItems:
    """A bounded, ten-minute memory of the items the last searches returned.

    `OrderedDict` is the LRU order: a lookup moves an entry to the end, and the oldest entries
    fall out once `entries` is exceeded. The lock is held only for dictionary work.
    """

    def __init__(
        self,
        entries: int = CACHE_ENTRIES,
        seconds: float = CACHE_SECONDS,
        *,
        clock=time.monotonic,
    ):
        self._entries = max(1, entries)
        self._seconds = seconds
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, _Item]] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, item: _Item) -> None:
        with self._lock:
            self._items[item.item_id] = (self._clock() + self._seconds, item)
            self._items.move_to_end(item.item_id)
            while len(self._items) > self._entries:
                self._items.popitem(last=False)

    def get(self, item_id: str) -> _Item | None:
        with self._lock:
            found = self._items.get(item_id)
            if found is None:
                return None
            expires, item = found
            if self._clock() >= expires:
                del self._items[item_id]
                return None
            self._items.move_to_end(item_id)
            return item

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def _text(value: object) -> str:
    """A trimmed string from the answer, or "" for anything else (never trusts a type)."""
    return value.strip() if isinstance(value, str) else ""


def _number(value: object) -> int | None:
    """A positive integer from an int/float/string, or None (bools are not numbers)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str) and value.strip().isdigit() and len(value.strip()) <= 20:
        try:
            number = int(value.strip())
        except ValueError:  # absurdly long digit strings are not a size or timestamp
            return None
    else:
        return None
    return number if number > 0 else None


def _year(timestamp: int | None) -> int | None:
    """The UTC year of an API timestamp (seconds; milliseconds are tolerated)."""
    if timestamp is None:
        return None
    seconds = timestamp // 1000 if timestamp > 10**12 else timestamp
    try:
        year = datetime.fromtimestamp(seconds, tz=UTC).year
    except (OverflowError, OSError, ValueError):
        return None
    # The metadata form rejects a year outside MIN_YEAR..next year; do not prefill one.
    return _fields.year(year)


def _seconds(timestamp: int | None) -> int | None:
    """An API timestamp in seconds (milliseconds are tolerated), or None when it is no date."""
    if timestamp is None:
        return None
    seconds = timestamp // 1000 if timestamp > 10**12 else timestamp
    try:
        datetime.fromtimestamp(seconds, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None
    return seconds


def episode_numbers(title: str) -> tuple[int | None, int | None]:
    """The (season, episode) a programme title states, or (None, None) when it states none.

    The first pattern that matches wins, the most specific first: `S01E03` (also `S1 E3`,
    `S05/E02`), `Staffel 2, Folge 5`, `Folge 3` / `Teil 3` (season 1 then) and `(3/8)` (episode 3
    of 8, season 1). A title such as "Folge 50: Wettersturz (S05/E02)" is the second episode of
    season 5, so the tag beats the running number. An episode is 1..9999 and a season 0..9999
    (the server's limits); an out-of-range number, "Teil 0" or "(9/8)" is no match.
    """
    for pattern in (_SEASON_EPISODE_TAG, _SEASON_AND_EPISODE_WORDS):
        found = pattern.search(title)
        if found and int(found.group(2)) >= 1:
            return int(found.group(1)), int(found.group(2))
    found = _EPISODE_WORD.search(title)
    if found and int(found.group(1)) >= 1:
        return 1, int(found.group(1))
    found = _EPISODE_OF_TOTAL.search(title)
    if found and 1 <= int(found.group(1)) <= int(found.group(2)):
        return 1, int(found.group(1))
    return None, None


def _is_allowed_https(url: object) -> bool:
    """https, no login, and a host on `SPEC.allowed_hosts` (used for `page_url`)."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username is not None or parts.password is not None:
        return False
    host = (parts.hostname or "").rstrip(".").lower()
    return bool(host) and SPEC.allows_host(host)


def _stable_id(channel: str, topic: str, title: str, timestamp: int | None) -> str:
    """A stable key for an item whose API answer had no usable `id`."""
    raw = "\0".join((channel, topic, title, "" if timestamp is None else str(timestamp)))
    return "mv-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _item_id(value: object, channel: str, topic: str, title: str, timestamp: int | None) -> str:
    """The API's id when it has the documented shape, otherwise a stable derived key."""
    if isinstance(value, str):
        candidate = value.strip()
        if len(candidate) <= MAX_ID_LENGTH and _ITEM_ID.fullmatch(candidate):
            return candidate
    return _stable_id(channel, topic, title, timestamp)


def _item(raw: object) -> _Item | None:
    """One API result as a `_Item`, or None when it cannot be shown (not a mapping, no title)."""
    if not isinstance(raw, Mapping):
        return None
    title = _text(raw.get("title"))
    if not title:
        return None
    channel = _text(raw.get("channel"))
    topic = _text(raw.get("topic"))
    timestamp = _number(raw.get("timestamp"))
    website = raw.get("url_website")
    return _Item(
        item_id=_item_id(raw.get("id"), channel, topic, title, timestamp),
        title=title,
        topic=topic,
        channel=channel,
        page_url=_text(website) if _is_allowed_https(website) else "",
        url_hd=_text(raw.get("url_video_hd")),
        url=_text(raw.get("url_video")),
        url_low=_text(raw.get("url_video_low")),
        size_bytes=_number(raw.get("size")),
        duration_s=_number(raw.get("duration")),
        year=_year(timestamp),
        published=_seconds(timestamp),
    )


def _programme_item(raw: object) -> ProgrammeItem | None:
    """One API result as a `ProgrammeItem`, or None when it cannot be used (as `_item`)."""
    if not isinstance(raw, Mapping):
        return None
    title = _text(raw.get("title"))
    if not title:
        return None
    channel = _text(raw.get("channel"))
    topic = _text(raw.get("topic"))
    timestamp = _number(raw.get("timestamp"))
    website = raw.get("url_website")
    return ProgrammeItem(
        api_id=_item_id(raw.get("id"), channel, topic, title, timestamp),
        channel=channel,
        topic=topic,
        title=title,
        description=clean_description(raw.get("description"), PROGRAMME_DESCRIPTION),
        published=_seconds(timestamp),
        duration_s=_number(raw.get("duration")),
        url_hd=_text(raw.get("url_video_hd")),
        url=_text(raw.get("url_video")),
        url_low=_text(raw.get("url_video_low")),
        page_url=_text(website) if _is_allowed_https(website) else "",
        size_bytes=_number(raw.get("size")),
    )


def _programme_body(topic: str, broadcaster: str, offset: int, size: int) -> dict[str, Any]:
    """The query of a programme: its topic (and broadcaster), newest first. The API finds the topic
    by words; the caller still compares it exactly."""
    queries: list[dict[str, Any]] = [{"fields": ["topic"], "query": topic}]
    if broadcaster:
        queries.append({"fields": ["channel"], "query": broadcaster})
    return {
        "queries": queries,
        "sortBy": "timestamp",
        "sortOrder": "desc",
        "future": False,
        "offset": offset,
        "size": size,
    }


def _results(payload: object) -> list[Any]:
    """`result.results` from the API answer, or a `SourceError` if the answer has another shape."""
    if not isinstance(payload, Mapping):
        raise SourceError("MediathekView sent an answer this app does not understand")
    if payload.get("err"):
        # Never echo it: it is untrusted text and may quote the query.
        raise SourceError("MediathekView reported an error for this search")
    result = payload.get("result")
    if not isinstance(result, Mapping):
        raise SourceError("MediathekView sent an answer this app does not understand")
    items = result.get("results")
    if not isinstance(items, list):
        raise SourceError("MediathekView sent an answer this app does not understand")
    return items


def _request_body(query: str, offset: int = 0, size: int = PAGE_SIZE) -> dict[str, Any]:
    """The documented query body: newest first, `size` hits from `offset` (#102)."""
    return {
        "queries": [{"fields": ["title", "topic"], "query": query}],
        "sortBy": "timestamp",
        "sortOrder": "desc",
        "future": False,
        "offset": offset,
        "size": size,
    }


def _total(payload: object) -> int | None:
    """`result.queryInfo.totalResults`, the number of hits for the whole query, if it is given."""
    if not isinstance(payload, Mapping):
        return None
    result = payload.get("result")
    info = result.get("queryInfo") if isinstance(result, Mapping) else None
    return _number(info.get("totalResults")) if isinstance(info, Mapping) else None


def _download_url(item: _Item) -> str:
    """The preferred usable address: HD, then the normal one, then the low one.

    An HD address from an unapproved host (or with a bad scheme) must not hide a valid normal
    address; validate each candidate and fall back. Log only if none works.
    """
    candidates = [value for value in (item.url_hd, item.url, item.url_low) if value]
    for value in candidates:
        try:
            _check_download_url(value, log=False)
            return value
        except SourceError:
            continue
    if candidates:
        _check_download_url(candidates[-1])  # logs a refused host and raises its reason
    raise SourceError("this MediathekView result has no downloadable address")


def _check_download_url(url: str, *, log: bool = True) -> None:
    """Refuse anything the download pipeline must not fetch; names the host, never the URL."""
    try:
        parts = urlsplit(url)
        _ = parts.port  # a malformed port raises ValueError
    except ValueError:
        raise SourceError("the download address cannot be read") from None
    if parts.scheme != "https":
        raise SourceError("the download address is not https")
    if parts.username is not None or parts.password is not None:
        raise SourceError("the download address carries a login")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise SourceError("the download address has no host")
    path = parts.path.lower()
    if path.endswith(_STREAM_SUFFIXES):
        raise SourceError("the download address is a stream playlist, not a file")
    if path.endswith(_PAGE_SUFFIXES):
        raise SourceError("the download address is a web page, not a file")
    if not SPEC.allows_host(host):
        shown = host[:80]
        if log:
            logger.warning(
                "mediathekview download host refused",
                extra={"source": SPEC.name, "host": shown},
            )
        raise SourceError(
            f"the download host {shown} is not on MediathekView's allowed-host list; "
            "the list can be extended in a merge request"
        )


def _extension(url: str) -> str:
    """The file extension to expect from the address, if it names one we know."""
    try:
        name = urlsplit(url).path.rsplit("/", 1)[-1]
    except ValueError:
        return ""
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return suffix if suffix in _EXTENSIONS else ""


extension_of = _extension  # the file extension an address names (public name for #154)


def usable_address(candidates: Sequence[str]) -> str:
    """The first of the addresses (in the order given) the download pipeline may fetch: https, no
    login, no playlist or page, host on `SPEC.allowed_hosts`. If none is usable the reason of
    the last one is raised as a `SourceError` (and a refused host is logged, as for a search
    download); no address at all is a `SourceError` too. No new host is ever added here."""
    for value in candidates:
        try:
            _check_download_url(value, log=False)
            return value
        except SourceError:
            continue
    if candidates:
        _check_download_url(candidates[-1])  # logs a refused host and raises its reason
    raise SourceError("this MediathekView result has no downloadable address")


class MediathekViewAdapter:
    """The `SourceAdapter` for MediathekViewWeb; one instance serves every search."""

    spec = SPEC

    def __init__(self, context: AdapterContext):
        self._fetcher = context.fetcher
        self._recent = _RecentItems()

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        text = validate_query(query)
        try:
            wanted = max(0, min(int(limit), PAGE_SIZE))
            start = max(0, int(offset))
        except (TypeError, ValueError):
            wanted, start = 0, 0
        if wanted == 0:
            return SearchList()
        payload = post_json(
            self._fetcher,
            API_URL,
            _request_body(text, start, wanted),
            user_agent=SPEC.user_agent,
            deadline=deadline,
        )
        raw_hits = _results(payload)
        found = SearchList()
        for raw in raw_hits[:wanted]:
            item = _item(raw)
            if item is None:
                continue
            self._recent.put(item)
            found.append(item.as_result())
        # The API counts every hit, also the ones this adapter cannot use, so the sum is what
        # tells whether another page exists (a page of unusable entries is not the last one).
        total = _total(payload)
        found.more = start + len(raw_hits) < total if total is not None else len(raw_hits) >= wanted
        found.total = total
        return found

    def programme(
        self, topic: str, broadcaster: str, offset: int, deadline: float, size: int = PAGE_SIZE
    ) -> ProgrammePage:
        """One page of the newest items of a programme (#154), from `offset`, `size` at most
        `PAGE_SIZE`. The caller (`SearchService.programme`) has taken a token of the source's
        bucket: one request per call, never more than one per second overall.

        Raises `SourceError` for an answer this app does not understand or a refused request.
        """
        text = validate_query(topic)
        channel = validate_query(broadcaster) if broadcaster else ""
        wanted = max(1, min(int(size), PAGE_SIZE))
        start = max(0, int(offset))
        payload = post_json(
            self._fetcher,
            API_URL,
            _programme_body(text, channel, start, wanted),
            user_agent=SPEC.user_agent,
            deadline=deadline,
        )
        raw_hits = _results(payload)
        items = tuple(item for item in map(_programme_item, raw_hits[:wanted]) if item is not None)
        return ProgrammePage(items, _total(payload), len(raw_hits[:wanted]))

    def programme_of(self, item_id: str) -> tuple[str, str] | None:
        """The (programme, broadcaster) of a search hit this adapter returned lately (#154), or None
        when it is gone from the ten-minute memory or the hit is no episode of a programme."""
        try:
            wanted = validate_item_id(item_id)
        except InvalidItemId:
            return None
        item = self._recent.get(wanted) if _ITEM_ID.fullmatch(wanted) else None
        if item is None or not item.topic:
            return None
        return item.topic, item.channel

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        """The addresses of an earlier search hit; no HTTP request is needed for this."""
        wanted = validate_item_id(item_id)
        if len(wanted) > MAX_ID_LENGTH or not _ITEM_ID.fullmatch(wanted):
            raise InvalidItemId("the item id has the wrong shape")
        item = self._recent.get(wanted)
        if item is None:
            raise SourceError(
                "this result is no longer known to MediathekView; please search again"
            )
        url = _download_url(item)
        _check_download_url(url)
        return DownloadPlan(
            kind="direct",
            url=url,
            title=sanitize_name(item.title, "download"),
            size_bytes=item.size_bytes,
            extension_hint=_extension(url),
        )


def build(context: AdapterContext) -> MediathekViewAdapter:
    """The registry factory (`ytp.search.AdapterContext` holds the shared SafeFetcher)."""
    return MediathekViewAdapter(context)
