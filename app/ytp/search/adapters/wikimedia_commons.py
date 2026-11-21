"""Wikimedia Commons as a search source (issue #99, overview #86).

Wikimedia Commons hosts freely licensed media. Only the MediaWiki API is used, never the HTML
pages:

* search: `GET https://commons.wikimedia.org/w/api.php` with `action=query`,
  `generator=search`, `gsrnamespace=6`, `gsrsearch=<q> filetype:video|audio`,
  `prop=imageinfo`, `iiprop=url|size|mime` and `format=json`;
* resolve: the same API with `pageids=<id>` (or `titles=<title>` for a hit whose answer had no
  page id) and the same `prop`/`iiprop`.

**Download host.** Commons serves files from `upload.wikimedia.org`, and that is the only host
this adapter will ever put into a `DownloadPlan`. The description page
(`commons.wikimedia.org`) is not a download address and is not on `allowed_hosts`; `page_url` is
therefore left empty rather than shown as a link. A hit whose `imageinfo[0].url` is not https,
carries a login, names a playlist or a page, or points at another host is skipped during the
search and refused during `resolve()` with the host named in the message (the log carries only the
source and the host, never the address or the query).

**Thumbnails (#141).** The API's `thumburl` is a different kind of address and has its own
check: https, no login, and exactly one of `SPEC.thumbnail_hosts` (`thumb.wikimedia.org`, where
Commons serves its resized pictures today, and `upload.wikimedia.org`, where it used to); no
wildcard. It never goes through the download-host check above. A refused thumbnail only means
"this hit has no picture": the hit stays, and the search logs ONE line at INFO (the hosts and how
many hits), never one WARNING per hit. For a sound file the API answers with the generic
file-type icon (`commons.wikimedia.org/w/resources/assets/file-type-icons/...`, not a picture of
the file): that is no thumbnail either, silently.

**Fairness.** Wikimedia asks clients to send an informative `User-Agent` and not to hammer the
servers. The `SourceSpec` sets one request per second (`burst=1`), enforced by the search
service's token bucket for search and resolve alike; the service's ten-minute cache covers
repeats. Requests are sequential: one `SafeFetcher` call per adapter call, no parallel fan-out.

**Untrusted answers.** Page ids, titles, sizes, mime types and URLs are all data from the
internet. Missing or malformed `imageinfo`, non-media mime types, oversized or non-UTF-8 values
and foreign hosts never raise an unexpected exception: a broken hit is skipped.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from ... import __version__
from ...metadata import sanitize_name
from ...safefetch import FetchError, check_url
from ..base import (
    DownloadPlan,
    InvalidItemId,
    SearchList,
    SearchResult,
    SourceError,
    SourceSpec,
    validate_item_id,
    validate_query,
)
from . import _fields
from ._http import get_json

logger = logging.getLogger(__name__)

NAME = "wikimedia_commons"
LABEL = "Wikimedia Commons"
HOMEPAGE = "https://commons.wikimedia.org"
# The MediaWiki API is the documented, shared interface of every Wikimedia wiki.
API_DOCS = "https://www.mediawiki.org/wiki/API:Main_page"
TERMS_URL = "https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use"
REPO_URL = "https://github.com/Peroquee/i-will-download-a-car"
USER_AGENT = f"youtube-premium/{__version__} (+{REPO_URL})"

API_URL = "https://commons.wikimedia.org/w/api.php"
DESCRIPTION_URL = "https://commons.wikimedia.org/wiki/"
DOWNLOAD_HOST = "upload.wikimedia.org"
# Where the API's `thumburl` points since 2026 (found with a real search, #141); the older
# upload.wikimedia.org form stays allowed. An exact list: no wildcard on wikimedia.org.
THUMBNAIL_HOSTS = ("thumb.wikimedia.org", DOWNLOAD_HOST)
# For an audio file `thumburl` is Commons' generic file-type icon, not a picture of the file.
FILE_ICON_HOST = "commons.wikimedia.org"
FILE_ICON_PATH = "/w/resources/assets/file-type-icons/"
THUMBNAIL_WIDTH = 240

MAX_TITLE = 500
MAX_MIME = 100
MAX_PAGE_ID = 10**15
SEARCH_LIMIT = 50  # `gsrlimit`: one page, the most an ordinary client may ask (#102)
MAX_DURATION = 10**7
RECENT_ENTRIES = 1000
RECENT_SECONDS = 600.0

SPEC = SourceSpec(
    name=NAME,
    label=LABEL,
    homepage=HOMEPAGE,
    api_docs=API_DOCS,
    legal_basis=(
        "Wikimedia Commons hosts only freely licensed or public-domain media; no login, paywall "
        "or access control is bypassed."
    ),
    terms_url=TERMS_URL,
    rate_limit_per_second=1.0,
    burst=1,  # sequential requests, one per second, as the API etiquette asks
    user_agent=USER_AGENT,
    # The ONLY download host: Commons offers the original files there. The description pages on
    # commons.wikimedia.org are not downloadable media, so they are deliberately not listed.
    allowed_hosts=(DOWNLOAD_HOST,),
    kinds=("direct",),
    default_target="movies",
    # The API's own thumbnail (`iiurlwidth`, #135), served from thumb.wikimedia.org (#141).
    thumbnail_hosts=THUMBNAIL_HOSTS,
)

VIDEO_EXT = frozenset(
    {
        "webm", "ogv", "mp4", "m4v", "mkv", "mov", "avi", "mpeg", "mpg", "m2ts", "ts", "flv",
        "wmv", "3gp", "ogm",
    }
)  # fmt: skip
AUDIO_EXT = frozenset(
    {
        "mp3", "m4a", "m4b", "aac", "ogg", "oga", "opus", "flac", "wav", "wma", "aiff", "aif",
        "alac", "ape", "weba",
    }
)  # fmt: skip
PLAYLIST_SUFFIXES = (".m3u8", ".m3u", ".mpd", ".ism")
PAGE_SUFFIXES = (".html", ".htm", ".xhtml", ".php", ".asp", ".aspx")
# Mime types that are media but do not say video or audio (Ogg containers are used for both).
OGG_MIME = frozenset({"application/ogg", "application/x-ogg"})
MIME_EXTENSIONS = {
    "video/webm": "webm",
    "video/mp4": "mp4",
    "video/ogg": "ogv",
    "video/quicktime": "mov",
    "video/x-matroska": "mkv",
    "video/mpeg": "mpeg",
    "audio/mpeg": "mp3",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/webm": "weba",
    "application/ogg": "ogg",
}

# A numeric MediaWiki page id, or the stable key for a hit without one (`file-` + 32 hex).
PAGE_ID = re.compile(r"[1-9][0-9]{0,19}")
TITLE_KEY = re.compile(r"file-[0-9a-f]{32}")


@dataclass(frozen=True)
class _Hit:
    """One usable answer page: the result plus what `resolve()` needs to look it up again."""

    result: SearchResult
    item_id: str
    canonical_title: str


class _RecentTitles:
    """A bounded, ten-minute memory of the file titles behind derived item ids.

    Only hits whose answer carried no usable page id need this: their id is a hash, so the title
    has to be remembered to resolve them. Expiry and the entry cap keep it bounded.
    """

    def __init__(
        self,
        entries: int = RECENT_ENTRIES,
        seconds: float = RECENT_SECONDS,
        *,
        clock=time.monotonic,
    ):
        self._entries = max(1, entries)
        self._seconds = seconds
        self._clock = clock
        self._items: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._lock = threading.Lock()

    def put(self, item_id: str, title: str) -> None:
        with self._lock:
            self._items[item_id] = (self._clock() + self._seconds, title)
            self._items.move_to_end(item_id)
            while len(self._items) > self._entries:
                self._items.popitem(last=False)

    def get(self, item_id: str) -> str | None:
        with self._lock:
            found = self._items.get(item_id)
            if found is None:
                return None
            expires, title = found
            if self._clock() >= expires:
                del self._items[item_id]
                return None
            self._items.move_to_end(item_id)
            return title

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)


def search_url(query: str, limit: int = SEARCH_LIMIT, offset: int = 0) -> str:
    """The search address from issue #99 with the query URL-encoded; `gsrlimit` hits from
    `gsroffset` is the API's own paging (#102; without a limit it gives only ten)."""
    params = [
        ("action", "query"),
        ("generator", "search"),
        ("gsrnamespace", "6"),
        ("gsrsearch", f"{query} filetype:video|audio"),
        ("gsrlimit", str(max(1, min(int(limit), SEARCH_LIMIT)))),
        ("gsroffset", str(max(0, int(offset)))),
        ("gsrinfo", "totalhits"),  # `query.searchinfo.totalhits`, in the same request (#104)
        ("prop", "imageinfo"),
        ("iiprop", "url|size|mime"),
        ("iiurlwidth", str(THUMBNAIL_WIDTH)),  # adds `thumburl`: a small picture of the file (#135)
        ("format", "json"),
    ]
    return f"{API_URL}?{urlencode(params)}"


def _lookup_params(**key: str) -> str:
    params = [
        ("action", "query"),
        ("prop", "imageinfo"),
        ("iiprop", "url|size|mime"),
        *key.items(),
        ("format", "json"),
    ]
    return f"{API_URL}?{urlencode(params)}"


def page_lookup_url(page_id: str) -> str:
    """The API address for one page id (`action=query&prop=imageinfo&...&pageids=...`)."""
    return _lookup_params(pageids=page_id)


def title_lookup_url(title: str) -> str:
    """The API address for one file title (used only for a hit without a page id)."""
    return _lookup_params(titles=title)


def _duration(value: object) -> int | None:
    """A whole number of seconds from the API's duration, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            number = float(value)  # an absurd JSON integer can overflow here
        except (OverflowError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        seconds = round(number)
    elif isinstance(value, str) and len(value.strip()) <= 20:
        try:
            seconds = round(float(value.strip()))
        except (ValueError, OverflowError):
            return None
    else:
        return None
    return seconds if 0 < seconds <= MAX_DURATION else None


def _page_id(value: object) -> int | None:
    number = _fields.positive_int(value)
    return number if number is not None and number <= MAX_PAGE_ID else None


def _item_id(page_id: int | None, title: str) -> str:
    """The page id, or a stable key derived from the file title when the answer has none."""
    if page_id is not None:
        return str(page_id)
    return "file-" + hashlib.sha256(title.encode("utf-8")).hexdigest()[:32]


def _path_extension(url: str) -> str:
    try:
        name = urlsplit(url).path.rsplit("/", 1)[-1]
    except ValueError:
        return ""
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _media_kind(mime: str, url: str) -> str:
    """'video', 'audio' or "" — a thumbnail, page or non-media mime is never a hit."""
    mime = mime.lower()
    if mime.startswith("video/"):
        return "video"
    if mime.startswith("audio/"):
        return "audio"
    if mime in OGG_MIME:
        extension = _path_extension(url)
        if extension in VIDEO_EXT:
            return "video"
        if extension in AUDIO_EXT:
            return "audio"
    return ""


def _extension(mime: str, url: str) -> str:
    """The file extension to expect: from the URL when it names one we know, else from mime."""
    extension = _path_extension(url)
    if extension in (VIDEO_EXT | AUDIO_EXT):
        return extension
    return MIME_EXTENSIONS.get(mime.lower(), "")


def _imageinfo(page: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The first imageinfo entry of a page, if it is an object."""
    imageinfo = page.get("imageinfo")
    if not isinstance(imageinfo, list) or not imageinfo:
        return None
    first = imageinfo[0]
    return first if isinstance(first, Mapping) else None


def _download_url_or_none(url: object) -> str:
    """The normalised download address if it may be used, else "" (search: skip the hit)."""
    try:
        return _checked_download_url(url)
    except SourceError:
        return ""


def _thumbnail_url_or_none(url: object, refused: Counter[str] | None = None) -> str:
    """The API's thumbnail address if it may be fetched, else "" (the hit simply has none).

    Only the thumbnail rule applies (#141): https, no login, exactly one of `THUMBNAIL_HOSTS`.
    The download-host check is not used here. A refused host is counted in `refused` (the search
    logs it once); the generic file-type icon of a sound file is no thumbnail and not counted."""
    if not isinstance(url, str) or not url.strip():
        return ""
    try:
        parts = urlsplit(url.strip())
        _ = parts.port  # a malformed port raises ValueError
    except ValueError:
        return ""
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme == "https" and host == FILE_ICON_HOST and parts.path.startswith(FILE_ICON_PATH):
        return ""
    if (
        parts.scheme != "https"
        or parts.username is not None
        or parts.password is not None
        or host not in THUMBNAIL_HOSTS
    ):
        if refused is not None:
            refused[host[:80] or "(none)"] += 1
        return ""
    try:
        return check_url(url.strip()).url
    except FetchError:
        if refused is not None:
            refused[host] += 1
        return ""


def _checked_download_url(url: object) -> str:
    """Refuse anything but https on upload.wikimedia.org; names the host, never the address."""
    if not isinstance(url, str) or not url.strip():
        raise SourceError("the download address is not usable text")
    try:
        parts = urlsplit(url.strip())
        _ = parts.port  # a malformed port raises ValueError
    except ValueError:
        raise SourceError("the download address cannot be read") from None
    if parts.scheme != "https":
        raise SourceError("the download address is not https")
    host = (parts.hostname or "").rstrip(".").lower()
    shown = host[:80] or "(none)"
    if parts.username is not None or parts.password is not None:
        raise SourceError(f"the download address for host {shown} carries a login")
    if host != DOWNLOAD_HOST:
        logger.warning(
            "wikimedia_commons download host refused",
            extra={"source": NAME, "host": shown},
        )
        raise SourceError(
            f"the download host {shown} is not {DOWNLOAD_HOST}; Wikimedia Commons downloads "
            "must come from upload.wikimedia.org"
        )
    path = parts.path.lower()
    if path.endswith(PLAYLIST_SUFFIXES):
        raise SourceError(f"the download address on host {shown} is a stream playlist, not a file")
    if path.endswith(PAGE_SUFFIXES):
        raise SourceError(f"the download address on host {shown} is a web page, not a file")
    try:
        return check_url(url).url
    except FetchError as error:
        raise SourceError(error.message) from None


def _page_url(title: str) -> str:
    """The description page as a link, only when its host is on the spec's allowed list."""
    url = DESCRIPTION_URL + quote(title.replace(" ", "_"), safe=":/")
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme != "https" or not host or not SPEC.allows_host(host):
        return ""
    return url


def _hit(page: object, key: object = None, refused: Counter[str] | None = None) -> _Hit | None:
    """One answer page as a hit, or None if it cannot be shown (hostile pages leave nothing).
    A thumbnail address that is refused never drops the hit; `refused` counts its host."""
    if not isinstance(page, Mapping):
        return None
    title = _fields.text(page.get("title"), MAX_TITLE)
    if not title:
        return None
    imageinfo = _imageinfo(page)
    if imageinfo is None:
        return None
    url = _download_url_or_none(imageinfo.get("url"))
    if not url:
        return None
    mime = _fields.text(imageinfo.get("mime"), MAX_MIME)
    kind = _media_kind(mime, url)
    if not kind:
        return None
    # The pages object is keyed by page id; use the key when the page object omits it.
    page_id = _page_id(page.get("pageid"))
    if page_id is None:
        page_id = _page_id(key)
    item_id = _item_id(page_id, title)
    metadata = {"title": sanitize_name(title, item_id)}
    return _Hit(
        result=SearchResult(
            source=NAME,
            item_id=item_id,
            title=title,
            page_url=_page_url(title),
            size_bytes=_fields.positive_int(imageinfo.get("size")),
            duration_s=_duration(imageinfo.get("duration")),
            kind="direct",
            suggested_target="movies" if kind == "video" else "music",
            suggested_metadata=metadata,
            # Its own check (#141): a sound file's generic icon or a foreign host means no picture.
            thumbnail_url=_thumbnail_url_or_none(imageinfo.get("thumburl"), refused),
        ),
        item_id=item_id,
        canonical_title=title,
    )


def _total_hits(payload: object) -> int | None:
    """`query.searchinfo.totalhits`, the number of hits of the whole query, when it is given."""
    query = payload.get("query") if isinstance(payload, Mapping) else None
    info = query.get("searchinfo") if isinstance(query, Mapping) else None
    found = info.get("totalhits") if isinstance(info, Mapping) else None
    if isinstance(found, int) and not isinstance(found, bool) and found >= 0:
        return found
    return None


def parse_hits(payload: object, limit: int) -> list[_Hit]:
    """The usable pages of a search answer, in the API's search order, at most `limit`."""
    if limit <= 0 or not isinstance(payload, Mapping):
        return []
    query = payload.get("query")
    if not isinstance(query, Mapping):
        return []
    pages = query.get("pages")
    if isinstance(pages, Mapping):
        candidates = list(pages.items())
    elif isinstance(pages, list):
        candidates = [(None, page) for page in pages]
    else:
        return []

    numbered: list[tuple[float, _Hit]] = []
    refused: Counter[str] = Counter()
    for key, page in candidates:
        hit = _hit(page, key, refused)
        if hit is None:
            continue
        index = page.get("index") if isinstance(page, Mapping) else None
        position = (
            float(min(max(index, 0), 10**9))
            if isinstance(index, int) and not isinstance(index, bool)
            else 1e9
        )
        numbered.append((position, hit))
    numbered.sort(key=lambda pair: pair[0])
    if refused:
        # One line per search, not one per hit (#141); hosts only, never an address or query.
        logger.info(
            "wikimedia_commons thumbnail host refused",
            extra={
                "source": NAME,
                "hosts": [host for host, _ in refused.most_common(5)],
                "hits": sum(refused.values()),
            },
        )
    return [hit for _, hit in numbered[:limit]]


def parse_search(payload: object, limit: int) -> list[SearchResult]:
    """The results of a search answer, at most `limit`; bad pages are skipped."""
    return [hit.result for hit in parse_hits(payload, limit)]


def _plan_title(value: object, fallback: str) -> str:
    title = _fields.text(value, MAX_TITLE)
    return sanitize_name(title, fallback) if title else fallback


def _plan(payload: object, item_id: str, title: str | None = None) -> DownloadPlan:
    """The direct download plan from a `prop=imageinfo` answer, or a readable `SourceError`."""
    if not isinstance(payload, Mapping):
        raise SourceError("the Wikimedia Commons answer is not a JSON object")
    query = payload.get("query")
    if not isinstance(query, Mapping):
        raise SourceError("the Wikimedia Commons answer has no query")
    pages = query.get("pages")
    if isinstance(pages, Mapping):
        candidates = list(pages.values())
    elif isinstance(pages, list):
        candidates = pages
    else:
        raise SourceError("the Wikimedia Commons answer has no pages")

    # A lookup asks for one page; the answer may still include several. When the requested page
    # is in it, only that page may answer: a hit for another file would be a silent mix-up.
    objects = [page for page in candidates if isinstance(page, Mapping)]
    requested = int(item_id) if PAGE_ID.fullmatch(item_id) else None
    if requested is not None:
        matching = [page for page in objects if _page_id(page.get("pageid")) == requested]
    elif title is not None:
        matching = [page for page in objects if page.get("title") == title]
    else:
        matching = []
    if matching:
        objects = matching

    for page in objects:
        imageinfo = _imageinfo(page)
        if imageinfo is None:
            continue
        url = _checked_download_url(imageinfo.get("url"))
        mime = _fields.text(imageinfo.get("mime"), MAX_MIME)
        if not _media_kind(mime, url):
            raise SourceError("the Wikimedia Commons file is not a video or audio file")
        title = _plan_title(page.get("title"), item_id)
        return DownloadPlan(
            kind="direct",
            url=url,
            title=title,
            size_bytes=_fields.positive_int(imageinfo.get("size")),
            extension_hint=_extension(mime, url),
        )
    raise SourceError("the Wikimedia Commons answer holds no downloadable video or audio file")


class WikimediaCommonsAdapter:
    """The `SourceAdapter` for Wikimedia Commons; all HTTP goes through the shared fetcher."""

    spec = SPEC

    def __init__(self, context: Any):
        self._fetcher = context.fetcher
        self._recent = _RecentTitles()

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        text = validate_query(query)
        try:
            wanted = max(0, min(int(limit), SEARCH_LIMIT))
            start = max(0, int(offset))
        except (TypeError, ValueError):
            wanted, start = 0, 0
        if wanted == 0:
            return SearchList(more=False)
        payload = get_json(
            self._fetcher,
            search_url(text, wanted, start),
            user_agent=SPEC.user_agent,
            deadline=deadline,
        )
        hits = parse_hits(payload, wanted)
        for hit in hits:
            if TITLE_KEY.fullmatch(hit.item_id):
                self._recent.put(hit.item_id, hit.canonical_title)
        results = SearchList(hit.result for hit in hits)
        # MediaWiki says there is a next page with a `continue` block (`gsroffset`).
        more = payload.get("continue") if isinstance(payload, Mapping) else None
        results.more = isinstance(more, Mapping) and "gsroffset" in more
        results.total = _total_hits(payload)
        return results

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        """Look the page up again by id (or remembered title) and return its direct file address."""
        wanted = validate_item_id(item_id)
        title: str | None = None
        if PAGE_ID.fullmatch(wanted):
            url = page_lookup_url(wanted)
        elif TITLE_KEY.fullmatch(wanted):
            title = self._recent.get(wanted)
            if title is None:
                raise SourceError(
                    "this Wikimedia Commons file is no longer known; please search again"
                )
            url = title_lookup_url(title)
        else:
            raise InvalidItemId("this Wikimedia Commons item id has the wrong shape")
        payload = get_json(
            self._fetcher,
            url,
            user_agent=SPEC.user_agent,
            deadline=deadline,
        )
        return _plan(payload, wanted, title)
