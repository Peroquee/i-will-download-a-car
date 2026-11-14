"""Internet Archive as a search source (issue #92, overview #86).

The Archive hosts items whose uploaders state a licence (usually a Creative Commons or public
domain address in `metadata.licenseurl`, occasionally free text in `metadata.rights`). That
licence is shown with every hit; an item whose entry does not carry a CC or public-domain
statement is still shown, marked "Lizenz unbekannt". Only the Archive's JSON API is used, never
its HTML pages:

* search: `GET https://archive.org/advancedsearch.php` (mediatype movies or audio);
* resolve: `GET https://archive.org/metadata/<identifier>`.

An item with several video/audio files is downloaded through its "Archive BitTorrent"
(`https://archive.org/download/<id>/<id>_archive.torrent`); an item with exactly one video or
audio file becomes a direct download. The torrent or file address is built here from the
validated identifier, never taken from the answer, and is checked against https and the allowed
host before it leaves the adapter.

The Archive asks bots to identify themselves honestly and to send at most one request per
second. The `SourceSpec` rate limit (1/s, burst 1) makes the search service wait; its token
bucket is shared by search and resolve. The service's ten-minute cache covers repeats. A 429 or
5xx answer from the shared `SafeFetcher` becomes a `SourceError` that the page shows as a
warning; the adapter never retries on its own.

Every field of an API answer is untrusted. Missing or malformed docs, non-text values, foreign
hosts, over-long fields and non-UTF-8 answers are skipped or become a `SourceError`; no exception
of another type escapes.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from ... import __version__
from ...metadata import MIN_YEAR, sanitize_name
from ...safefetch import FetchError, check_url
from ..base import (
    DownloadPlan,
    InvalidItemId,
    SearchList,
    SearchResult,
    SourceError,
    SourceSpec,
)
from ._http import get_json

NAME = "internet_archive"
LABEL = "Internet Archive"
HOMEPAGE = "https://archive.org"
API_DOCS = "https://archive.org/developers/"
TERMS_URL = "https://archive.org/about/terms.php"
USER_AGENT = f"youtube-premium/{__version__} (+https://github.com/Peroquee/i-will-download-a-car)"
UNKNOWN_LICENCE = "Lizenz unbekannt"

SEARCH_URL = "https://archive.org/advancedsearch.php"
METADATA_URL = "https://archive.org/metadata/"
DOWNLOAD_URL = "https://archive.org/download/"
DETAILS_URL = "https://archive.org/details/"

# The API's fields (issue #92). `fl[]` restricts the answer, so `rights` must be requested
# explicitly; otherwise an item whose only licence statement is `rights` looks unlicensed.
SEARCH_FIELDS = (
    "identifier",
    "title",
    "mediatype",
    "licenseurl",
    "rights",
    "item_size",
    "downloads",
    "creator",
    "date",
)
SEARCH_ROWS = 50  # one page (#102)
MAX_IDENTIFIER = 100
MAX_TITLE = 500
MAX_METADATA_NAME = 500
MAX_CREATOR = 200
MAX_LICENCE = 2000
YEAR_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")

# The identifier rule from #92; the same one is applied while resolving and while searching.
IDENTIFIER = re.compile(r"[A-Za-z0-9._-]{1,100}")

VIDEO_EXT = frozenset(
    {
        "mp4", "m4v", "mkv", "webm", "ogv", "avi", "mov", "mpeg", "mpg", "m2ts", "ts",
        "flv", "wmv", "3gp",
    }
)  # fmt: skip
AUDIO_EXT = frozenset(
    {
        "mp3", "m4a", "m4b", "ogg", "oga", "opus", "flac", "wav", "aac", "wma", "aiff",
        "aif", "alac", "ape",
    }
)  # fmt: skip
# Format labels the Archive uses when a file name has no extension we know.
VIDEO_FORMATS = (
    "video", "mpeg4", "mpeg-4", "h.264", "h264", "hevc", "webm", "matroska", "quicktime",
    "cinepack", "xvid", "divx", "mpeg2", "mpeg-2",
)  # fmt: skip
AUDIO_FORMATS = (
    "audio", "mp3", "mpeg audio", "vbr mp3", "ogg vorbis", "flac", "wave", "aac", "opus",
    "mpeg-4 audio",
)  # fmt: skip

SPEC = SourceSpec(
    name=NAME,
    label=LABEL,
    homepage=HOMEPAGE,
    api_docs=API_DOCS,
    legal_basis=(
        "The Internet Archive hosts these items with the licence their uploader states in the "
        "item metadata (licenseurl or rights). The adapter shows that licence with every hit; "
        "no login, paywall or access control is bypassed."
    ),
    terms_url=TERMS_URL,
    rate_limit_per_second=1.0,
    user_agent=USER_AGENT,
    # SourceSpec.allows_host() already accepts subdomains, so this one entry covers
    # archive.org and *.archive.org; downloads only ever come from archive.org.
    allowed_hosts=("archive.org",),
    kinds=("torrent", "direct"),
    default_target="movies",
    burst=1,
)


def search_url(query: str, rows: int = SEARCH_ROWS, page: int = 1) -> str:
    """The advancedsearch address for one query, as #92 specifies it; `page` (1-based) of `rows`
    hits is the API's own paging (#102)."""
    params: list[tuple[str, str]] = [("q", f"{query} AND mediatype:(movies OR audio)")]
    params.extend(("fl[]", field) for field in SEARCH_FIELDS)
    params.extend((("rows", str(rows)), ("page", str(page)), ("output", "json")))
    return f"{SEARCH_URL}?{urlencode(params)}"


def metadata_url(identifier: str) -> str:
    return f"{METADATA_URL}{identifier}"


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
    # text we can show or log. Normal punctuation and markup are fine: the page escapes them.
    if any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in text):
        return ""
    if any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        return ""
    return text


def _text(value: object, limit: int) -> str:
    """A usable single-line text: whitespace collapsed, or "" — never raises."""
    text = _raw_text(value, limit)
    return " ".join(text.split()) if text else ""


def _first_text(value: object, limit: int) -> str:
    """The first usable string of a value that may be a string or a list (the Archive does both)."""
    if isinstance(value, (list, tuple)):
        for item in value:
            text = _text(item, limit)
            if text:
                return text
        return ""
    return _text(value, limit)


def _positive_int(value: object) -> int | None:
    """A size or count from the API, or None; never raises on absurd values."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        try:
            number = int(value)
        except (ValueError, OverflowError):  # NaN or infinity from a non-standard JSON answer
            return None
    elif isinstance(value, str) and value.strip().isdigit() and len(value.strip()) <= 20:
        number = int(value.strip())
    else:
        return None
    return number if 0 < number <= 10**15 else None


def _year(date: str) -> int | None:
    match = YEAR_RE.search(date)
    if match is None:
        return None
    year = int(match.group(1))
    # The metadata form would reject this year (MIN_YEAR..next year), so do not prefill it.
    latest = datetime.now(UTC).year + 1
    return year if MIN_YEAR <= year <= latest else None


def _is_cc_or_public_domain(url: str) -> bool:
    """Is this address a Creative Commons or public-domain statement we may call a licence?"""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    if host == "creativecommons.org" or host.endswith(".creativecommons.org"):
        path = urlsplit(url).path.lower()
        return path.startswith("/licenses/") or path.startswith("/publicdomain/")
    labels = host.split(".")
    return "publicdomain" in labels or "public-domain" in labels


def _licence_from_url(value: object) -> str:
    url = _first_text(value, MAX_LICENCE)
    if not url:
        return ""
    if not (url.startswith("https://") or url.startswith("http://")):
        return ""
    return url if _is_cc_or_public_domain(url) else ""


def _licence_from_rights(value: object) -> str:
    rights = _first_text(value, MAX_LICENCE)
    if not rights:
        return ""
    lower = rights.lower()
    markers = ("creative commons", "cc0", "cc by", "cc-by", "public domain", "publicdomain")
    return rights if any(marker in lower for marker in markers) else ""


def _licence(doc: dict[str, Any]) -> str:
    """The licence shown for a hit: a CC/PD address or text, else "Lizenz unbekannt".

    A `licenseurl` that is present but not a CC/public-domain statement is not turned into a
    licence by a friendly `rights` text: the entry's own licence address wins and is unknown.
    """
    url = _first_text(doc.get("licenseurl"), MAX_LICENCE)
    if url:
        return _licence_from_url(url) or UNKNOWN_LICENCE
    return _licence_from_rights(doc.get("rights")) or UNKNOWN_LICENCE


def _audio_target(title: str, creator: str, identifier: str) -> str:
    """music or audiobooks: the search answer has no collection field, so title words decide."""
    words = f"{title} {creator} {identifier}".lower()
    markers = (
        "audiobook",
        "audio book",
        "librivox",
        "spoken word",
        "spokenword",
        "unabridged",
        "read by",
        "narration",
    )
    return "audiobooks" if any(marker in words for marker in markers) else "music"


def _result(doc: object) -> SearchResult | None:
    """One search doc as a result, or None if it is malformed (a hostile doc leaves nothing)."""
    if not isinstance(doc, dict):
        return None
    identifier = _first_text(doc.get("identifier"), MAX_IDENTIFIER)
    if not identifier or not IDENTIFIER.fullmatch(identifier) or ".." in identifier:
        return None
    title = _first_text(doc.get("title"), MAX_TITLE)
    mediatype = _first_text(doc.get("mediatype"), 20).lower()
    if not title or mediatype not in {"movies", "audio"}:
        return None
    creator = _first_text(doc.get("creator"), MAX_CREATOR)
    date = _first_text(doc.get("date"), 100)
    # The metadata form validates a Name (<=200 characters, no slash/control characters); do
    # not prefill it with something the download endpoint would refuse.
    metadata: dict[str, Any] = {"title": sanitize_name(title, identifier)}
    if creator:
        author = sanitize_name(creator, "")
        if author:
            metadata["author"] = author
    year = _year(date)
    if year is not None:
        metadata["year"] = year
    if mediatype == "movies":
        kind, target = "torrent", "movies"
    else:
        # The search answer has no file list; a single audio track is the common direct case.
        kind, target = "direct", _audio_target(title, creator, identifier)
    return SearchResult(
        source=NAME,
        item_id=identifier,
        title=title,
        page_url=f"{DETAILS_URL}{identifier}",
        size_bytes=_positive_int(doc.get("item_size")),
        duration_s=None,  # not in the advancedsearch fields
        licence=_licence(doc),
        kind=kind,
        suggested_target=target,
        suggested_metadata=metadata,
    )


def _total(payload: object) -> int | None:
    """`response.numFound`, the number of hits of the whole query, when the answer gives it."""
    response = payload.get("response") if isinstance(payload, dict) else None
    found = response.get("numFound") if isinstance(response, dict) else None
    if isinstance(found, int) and not isinstance(found, bool) and found >= 0:
        return found
    return None


def _more(payload: object, start: int, rows: int) -> bool:
    """Is there a page after this one? `response.numFound` counts every hit of the query; without
    it a full page of docs means "maybe"."""
    response = payload.get("response") if isinstance(payload, dict) else None
    if not isinstance(response, dict):
        return False
    docs = response.get("docs")
    shown = len(docs) if isinstance(docs, list) else 0
    found = response.get("numFound")
    if isinstance(found, int) and not isinstance(found, bool):
        return start + shown < found
    return shown >= rows


def parse_search(payload: object, limit: int) -> list[SearchResult]:
    """The docs of an advancedsearch answer, at most `limit`; bad docs are skipped."""
    if limit <= 0 or not isinstance(payload, dict):
        return []
    response = payload.get("response")
    if not isinstance(response, dict):
        return []
    docs = response.get("docs")
    if not isinstance(docs, list):
        return []
    results: list[SearchResult] = []
    for doc in docs:
        if len(results) >= limit:
            break
        result = _result(doc)
        if result is not None:
            results.append(result)
    return results


def _file_name(file: object) -> str:
    """A relative path inside the item (the Archive uses ``Content/…``), or "" if unsafe."""
    if not isinstance(file, dict):
        return ""
    name = _raw_text(file.get("name"), MAX_METADATA_NAME)
    if not name or name.startswith("/") or "\\" in name:
        return ""
    if any(part in {"", ".", ".."} for part in name.split("/")):
        return ""
    return name


def _format(file: dict[str, Any]) -> str:
    return _text(file.get("format"), 100).lower()


def _media_kind(file: dict[str, Any]) -> str:
    """'video', 'audio' or "" — never a thumbnail, metadata or torrent file."""
    name = _file_name(file)
    if not name:
        return ""
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension in VIDEO_EXT:
        return "video"
    if extension in AUDIO_EXT:
        return "audio"
    if extension:
        return ""
    label = _format(file)
    if any(hint in label for hint in VIDEO_FORMATS):
        return "video"
    if any(hint in label for hint in AUDIO_FORMATS):
        return "audio"
    return ""


def _checked_url(url: str) -> str:
    """Normalise and refuse anything but https on an allowed host (the adapter's own gate)."""
    try:
        target = check_url(url)
    except FetchError as error:
        raise SourceError(error.message) from None
    if target.scheme != "https" or not SPEC.allows_host(target.host):
        raise SourceError("the source named a download address this app may not use")
    return target.url


def _file_size(file: dict[str, Any]) -> int | None:
    return _positive_int(file.get("size"))


def _plan_title(value: object, fallback: str) -> str:
    """A title that can become one folder/file name (no slash, at most 200 characters)."""
    title = _text(value, MAX_TITLE)
    return sanitize_name(title, fallback) if title else fallback


def _plan(payload: object, identifier: str) -> DownloadPlan:
    if not isinstance(payload, dict):
        raise SourceError("the metadata answer is not a JSON object")
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    files_value = payload.get("files")
    files = (
        [file for file in files_value if isinstance(file, dict)]
        if isinstance(files_value, list)
        else []
    )

    media: list[tuple[str, dict[str, Any]]] = []
    for file in files:
        kind = _media_kind(file)
        if kind:
            media.append((kind, file))
    if not media:
        raise SourceError("the item has no video or audio file")

    title = _plan_title(metadata.get("title"), identifier)
    size = _positive_int(metadata.get("item_size")) or _positive_int(payload.get("item_size"))

    if len(media) > 1:
        # Several content files (originals and/or derivatives): the Archive BitTorrent is the
        # canonical way to fetch the whole item. Only use it when the metadata lists it; a
        # conventional URL for an item without one would be a 404 handed to qBittorrent.
        if not any(
            _format(file) == "archive bittorrent"
            or _file_name(file).lower().endswith("_archive.torrent")
            for file in files
        ):
            raise SourceError("the item has several files but no Archive BitTorrent")
        url = _checked_url(f"{DOWNLOAD_URL}{identifier}/{identifier}_archive.torrent")
        return DownloadPlan(
            kind="torrent",
            url=url,
            title=title,
            size_bytes=size,
        )

    file = media[0][1]
    name = _file_name(file)
    if not name:
        raise SourceError("the item's only media file has no usable name")
    # The file name may be a relative path (``Content/…``) and is already URL-encoded by the
    # Archive for some items: keep '/' and '%' so neither is double-encoded, encode the rest.
    url = _checked_url(f"{DOWNLOAD_URL}{identifier}/{quote(name, safe='/%')}")
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension not in (VIDEO_EXT | AUDIO_EXT):
        extension = ""
    return DownloadPlan(
        kind="direct",
        url=url,
        title=title,
        size_bytes=_file_size(file) or size,
        extension_hint=extension,
    )


class InternetArchiveAdapter:
    """The `SourceAdapter` for `ytp.search.REGISTRY`; all HTTP goes through the shared fetcher."""

    spec = SPEC

    def __init__(self, context: Any):
        self._fetcher = context.fetcher

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]:
        if int(limit) <= 0:
            return SearchList(more=False)
        rows = min(int(limit), SEARCH_ROWS)
        start = max(0, int(offset))
        payload = get_json(
            self._fetcher,
            search_url(query, rows, start // rows + 1),
            user_agent=USER_AGENT,
            deadline=deadline,
        )
        results = SearchList(parse_search(payload, rows))
        results.more = _more(payload, start, rows)
        results.total = _total(payload)
        return results

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan:
        # The source's own, stricter id rule (#92) is checked again here: `resolve()` is a
        # boundary of its own, even when the service already validated the common shape.
        if not isinstance(item_id, str) or not IDENTIFIER.fullmatch(item_id) or ".." in item_id:
            raise InvalidItemId("this Internet Archive identifier has the wrong shape")
        payload = get_json(
            self._fetcher,
            metadata_url(item_id),
            user_agent=USER_AGENT,
            deadline=deadline,
        )
        return _plan(payload, item_id)
