"""LibriVox as a search source (issue #98, overview #86).

LibriVox publishes audiobooks that volunteers read from texts in the public domain. Every
recording is itself released into the public domain; that is the legal basis in `SPEC` and the
`LICENCE` every hit shows. The adapter asks only the project's JSON API, never its HTML pages:

* search: `GET https://librivox.org/api/feed/audiobooks` with `title`, `format=json`,
  `extended=1` and a `limit` of at most 50 (the API's default; #98);
* resolve: the same endpoint with the documented `id` parameter, so a result can still be
  downloaded after a restart.

**Fairness.** `SPEC` allows one request per second (`burst=1`); the search service's token bucket
applies it to both search and resolve, and its ten-minute cache covers repeats. A `429`,
`Retry-After` or 5xx answer from the shared `SafeFetcher` becomes a `SourceError` warning; the
adapter never retries on its own.

**Downloading.** A book's `url_iarchive` names its Archive.org details page (or `url_zip_file`
names a file inside the same item). The identifier is taken from that address and the Archive
BitTorrent is built here:
`https://archive.org/download/<id>/<id>_archive.torrent`. That is the preferred kind. Only when
the API gives no Archive identifier and the book has exactly one section with a direct audio file
does the adapter fall back to `kind="direct"` for that one file.

**Untrusted answers.** Every field is treated as hostile: titles with markup stay text, over-long
or non-text values are dropped, addresses on a host outside `SPEC.allowed_hosts` are refused with
a readable message that names the host (the log carries only the source and the host), and
non-UTF-8 answers become a `SourceError`. No exception of another type escapes `search()` or
`resolve()`.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, unquote, urlencode, urlsplit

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
)
from ._http import get_json

if TYPE_CHECKING:  # no import at runtime: `ytp.search.__init__` imports this module
    from .. import AdapterContext

logger = logging.getLogger(__name__)

NAME = "librivox"
LABEL = "LibriVox"
HOMEPAGE = "https://librivox.org"
API_DOCS = "https://librivox.org/api/info"
TERMS_URL = "https://librivox.org/pages/public-domain/"
REPO_URL = "https://github.com/Peroquee/i-will-download-a-car"
USER_AGENT = f"youtube-premium/{__version__} (+{REPO_URL})"

API_URL = "https://librivox.org/api/feed/audiobooks"
IA_DOWNLOAD_URL = "https://archive.org/download/"
SEARCH_LIMIT = 50  # the API's default and the upper bound #98 allows
MAX_ID = 20
MAX_TITLE = 500
MAX_AUTHOR = 200
MAX_URL = 2000
MAX_SECONDS = 10**9  # 31 years; anything above is not a duration we show

# LibriVox ids are the decimal project numbers the API returns as strings.
ID = re.compile(r"[0-9]{1,20}")
# An Archive.org identifier as the metadata API documents it; used to build a download address.
IA_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
AUDIO_EXT = frozenset({"mp3", "m4a", "m4b", "ogg", "oga", "opus", "flac", "wav", "aac"})

# What every hit shows: LibriVox's own statement about its recordings.
LICENCE = "Public Domain (LibriVox)"

SPEC = SourceSpec(
    name=NAME,
    label=LABEL,
    homepage=HOMEPAGE,
    api_docs=API_DOCS,
    legal_basis=(
        "LibriVox recordings are released into the public domain; the project states this on "
        "its public-domain page. No login, paywall or access control is bypassed."
    ),
    terms_url=TERMS_URL,
    rate_limit_per_second=1.0,
    user_agent=USER_AGENT,
    # SourceSpec.allows_host() accepts subdomains too, so this covers www.archive.org and the
    # download hosts the Archive uses, and the librivox.org catalogue pages.
    allowed_hosts=("librivox.org", "archive.org"),
    kinds=("torrent", "direct"),
    default_target="audiobooks",
    burst=1,
)


def search_url(query: str, limit: int, offset: int = 0) -> str:
    """The documented title search: `limit` books (capped at 50, #98) from `offset` (#102)."""
    wanted = max(1, min(int(limit), SEARCH_LIMIT))
    params = [
        ("title", query),
        ("format", "json"),
        ("extended", "1"),
        ("limit", str(wanted)),
        ("offset", str(max(0, int(offset)))),
    ]
    return f"{API_URL}?{urlencode(params)}"


def resolve_url(book_id: str) -> str:
    """The documented by-id lookup (the API's `id` parameter)."""
    params = [("id", book_id), ("format", "json"), ("extended", "1"), ("limit", "1")]
    return f"{API_URL}?{urlencode(params)}"


def _raw_text(value: object, limit: int) -> str:
    """A usable, trimmed text or "" — never raises, however odd the value."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        value = str(value)
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > limit:
        return ""
    # Control and format characters (including lone surrogates from a broken answer) are not
    # text we can show or log. Markup is fine: the page escapes it with textContent.
    if any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in text):
        return ""
    if any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        return ""
    return text


def _text(value: object, limit: int) -> str:
    """A usable single-line text: whitespace collapsed, or "" — never raises."""
    text = _raw_text(value, limit)
    return " ".join(text.split()) if text else ""


def _positive_int(value: object, maximum: int = 10**15) -> int | None:
    """A positive integer from the API, or None; never raises on absurd values."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        try:
            number = int(value)
        except (ValueError, OverflowError):  # NaN or infinity from a non-standard answer
            return None
    elif isinstance(value, str) and value.strip().isdigit() and len(value.strip()) <= 20:
        number = int(value.strip())
    else:
        return None
    return number if 0 < number <= maximum else None


def _author(book: dict[str, Any]) -> str:
    """The book's authors as one line, or "" when the answer carries none we can show."""
    names: list[str] = []
    authors = book.get("authors")
    if isinstance(authors, list):
        for entry in authors:
            if not isinstance(entry, dict):
                continue
            first = _text(entry.get("first_name"), 100)
            last = _text(entry.get("last_name"), 100)
            name = " ".join(part for part in (first, last) if part)
            if name and name not in names:
                names.append(name)
    if not names:
        single = _text(book.get("author"), MAX_AUTHOR)
        if single:
            names.append(single)
    return ", ".join(names)[:MAX_AUTHOR]


def _page_url(value: object) -> str:
    """The catalogue page when it is https on an allowed host, else "" (the hit stays)."""
    url = _text(value, MAX_URL)
    if not url:
        return ""
    try:
        target = check_url(url)
    except FetchError:
        return ""
    if target.scheme != "https" or not SPEC.allows_host(target.host):
        return ""
    return target.url


def _is_archive_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    return host == "archive.org" or host.endswith(".archive.org")


def _archive_identifier(value: object) -> str:
    """The Archive identifier named by a details/download/compress address, or "".

    Only archive.org (and its subdomains) is accepted; the path must start with one of the
    documented routes. The identifier is checked again against `IA_ID`.
    """
    url = _text(value, MAX_URL)
    if not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https"):
        return ""
    host = (parts.hostname or "").rstrip(".").lower()
    if not _is_archive_host(host):
        return ""
    segments = [segment for segment in parts.path.split("/") if segment]
    if len(segments) < 2 or segments[0] not in {"details", "download", "compress"}:
        return ""
    candidate = unquote(segments[1]).strip()
    if ".." in candidate or not IA_ID.fullmatch(candidate):
        return ""
    return candidate


def _ia_identifier(book: dict[str, Any]) -> str:
    """The item's Archive identifier from `url_iarchive`, else from `url_zip_file`."""
    for field in ("url_iarchive", "url_zip_file"):
        identifier = _archive_identifier(book.get(field))
        if identifier:
            return identifier
    return ""


def _single_section_url(book: dict[str, Any]) -> str:
    """The one section's address, or "" when the book has zero or several files.

    The address is returned unfiltered so `_plan()` can refuse a foreign host with a readable
    message and a log line that names it; the search path never uses it.
    """
    sections = book.get("sections")
    if not isinstance(sections, list):
        return ""
    found = [
        _text(section.get("listen_url"), MAX_URL)
        for section in sections
        if isinstance(section, dict)
    ]
    found = [url for url in found if url]
    return found[0] if len(found) == 1 else ""


def _extension(url: str) -> str:
    try:
        name = urlsplit(url).path.rsplit("/", 1)[-1]
    except ValueError:
        return ""
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return suffix if suffix in AUDIO_EXT else ""


def _result(book: object) -> SearchResult | None:
    """One API book as a result, or None when it cannot be shown safely."""
    if not isinstance(book, dict):
        return None
    book_id = _text(book.get("id"), MAX_ID)
    if not book_id or not ID.fullmatch(book_id):
        return None
    title = _text(book.get("title"), MAX_TITLE)
    if not title:
        return None
    author = _author(book)
    metadata: dict[str, Any] = {
        "author": sanitize_name(author, "LibriVox"),
        # The metadata form validates a Name (<=200 characters, no slash/control characters).
        "title": sanitize_name(title, book_id),
    }
    return SearchResult(
        source=NAME,
        item_id=book_id,
        title=title,
        page_url=_page_url(book.get("url_librivox")),
        size_bytes=None,  # the API states no size
        duration_s=_positive_int(book.get("totaltimesecs"), MAX_SECONDS),
        licence=LICENCE,
        kind="torrent",  # the Archive BitTorrent is the preferred download for every hit
        suggested_target="audiobooks",
        suggested_metadata=metadata,
    )


def _books(payload: object) -> list[Any]:
    """The API's `books` list, or a readable `SourceError` for another shape."""
    if not isinstance(payload, dict):
        raise SourceError("LibriVox sent an answer this app does not understand")
    books = payload.get("books")
    if not isinstance(books, list):
        raise SourceError("LibriVox sent an answer this app does not understand")
    return books


def parse_search(payload: object, limit: int) -> list[SearchResult]:
    """The books of a search answer, at most `limit`; malformed entries are skipped."""
    if limit <= 0:
        return []
    results: list[SearchResult] = []
    for book in _books(payload):
        if len(results) >= limit:
            break
        result = _result(book)
        if result is not None:
            results.append(result)
    return results


def _torrent_url(identifier: str) -> str:
    """The item's Archive BitTorrent; the identifier was validated before this is called."""
    name = quote(identifier, safe="")
    return _checked_url(f"{IA_DOWNLOAD_URL}{name}/{identifier}_archive.torrent")


def _checked_url(url: str) -> str:
    """Refuse anything but https on an allowed host; names the host, never the URL."""
    try:
        target = check_url(url)
    except FetchError as error:
        raise SourceError(error.message) from None
    if target.scheme != "https":
        raise SourceError("the download address is not https")
    if not SPEC.allows_host(target.host):
        shown = target.host[:80]
        logger.warning(
            "librivox download host refused",
            extra={"source": NAME, "host": shown},
        )
        raise SourceError(
            f"the download host {shown} is not on LibriVox's allowed-host list; "
            "the list can be extended in a merge request"
        )
    return target.url


def _find_book(books: list[Any], book_id: str) -> dict[str, Any] | None:
    for book in books:
        if not isinstance(book, dict):
            continue
        if _text(book.get("id"), MAX_ID) == book_id:
            return book
    return None


def _plan(book: dict[str, Any], book_id: str) -> DownloadPlan:
    """The preferred Archive BitTorrent, or the one direct audio file as a fallback."""
    title = _text(book.get("title"), MAX_TITLE)
    title = sanitize_name(title, book_id) if title else book_id
    identifier = _ia_identifier(book)
    if identifier:
        return DownloadPlan(kind="torrent", url=_torrent_url(identifier), title=title)
    direct = _single_section_url(book)
    if direct:
        url = _checked_url(direct)
        return DownloadPlan(
            kind="direct",
            url=url,
            title=title,
            extension_hint=_extension(url),
        )
    raise SourceError("this LibriVox recording has no Archive BitTorrent and no single audio file")


class LibriVoxAdapter:
    """The `SourceAdapter` for `ytp.search.REGISTRY`; all HTTP goes through the shared fetcher."""

    spec = SPEC

    def __init__(self, context: AdapterContext):
        self._fetcher = context.fetcher

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        try:
            wanted = max(0, min(int(limit), SEARCH_LIMIT))
            start = max(0, int(offset))
        except (TypeError, ValueError, OverflowError):
            wanted, start = 0, 0
        if wanted == 0:
            return SearchList(more=False)
        payload = get_json(
            self._fetcher,
            search_url(query, wanted, start),
            user_agent=USER_AGENT,
            deadline=deadline,
            not_found_empty=True,  # the API answers "no matches" with HTTP 404 (also past the end)
        )
        if not payload:
            return SearchList(more=False)
        results = SearchList(parse_search(payload, wanted))
        # The API gives no total: a full page of books (also unusable ones) may have a next page.
        results.more = len(_books(payload)) >= wanted
        return results

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        # The source's own id rule is checked again at this boundary.
        wanted = validate_item_id(item_id)
        if not ID.fullmatch(wanted):
            raise InvalidItemId("this LibriVox recording id has the wrong shape")
        payload = get_json(
            self._fetcher,
            resolve_url(wanted),
            user_agent=USER_AGENT,
            deadline=deadline,
            not_found_empty=True,
        )
        if not payload:
            raise SourceError("LibriVox does not know this recording; please search again")
        book = _find_book(_books(payload), wanted)
        if book is None:
            raise SourceError("LibriVox does not know this recording; please search again")
        return _plan(book, wanted)


def build(context: AdapterContext) -> LibriVoxAdapter:
    """The registry factory (`ytp.search.AdapterContext` holds the shared SafeFetcher)."""
    return LibriVoxAdapter(context)
