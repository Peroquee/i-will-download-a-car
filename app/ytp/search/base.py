"""The contract every search source fulfils (issue #87, overview #86).

A source is an adapter module under `ytp.search.adapters` plus a `SourceSpec`: its paperwork.
The spec says where the source lives, which API is used, why using it is legal, how fast it may
be asked and which hosts a download may come from. A source is added by a merge request that is
reviewed against the checklist in docs/search.md; there is no runtime field for one.

The browser never sends a download address. It sends `{source, item_id}`; the adapter's
`resolve()` turns the id into a `DownloadPlan`, and the server checks the plan's address against
the spec's `allowed_hosts` before anything is fetched. Every HTTP request an adapter makes goes
through `SafeFetcher` (public addresses only, through the VPN proxy).
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Protocol, runtime_checkable

from ..targets import TARGETS

# What a result is and how it is downloaded: a .torrent file (qBittorrent behind the VPN), a
# plain file over HTTP (the DirectWorker, through the VPN proxy), or a YouTube video (yt-dlp).
KINDS = ("torrent", "direct", "youtube")

QUERY_MIN, QUERY_MAX = 2, 120
MAX_DESCRIPTION = 300  # characters of a hit's description (#135)
_ITEM_ID = re.compile(r"[A-Za-z0-9._~:/@=+-]{1,200}")


class SourceError(Exception):
    """A source could not answer: it is down, slow, refused us (429) or sent nonsense.

    The message is shown to the user as a warning next to the other sources' results, so it names
    the problem in plain words and carries no address, query or secret.
    """


class InvalidQuery(ValueError):
    """The search text is not acceptable (too short, too long, control characters)."""


class InvalidItemId(ValueError):
    """An `item_id` the adapter does not recognise (wrong shape for this source)."""


def validate_query(text: object) -> str:
    """The query as a source gets it: trimmed, 2 to 120 printable characters, no control
    characters (also no newline or tab), spaces collapsed."""
    if not isinstance(text, str):
        raise InvalidQuery("the search text must be a string")
    if any(not (char.isprintable() or char == " ") for char in text):
        raise InvalidQuery("the search text contains characters that cannot be printed")
    query = " ".join(text.split())
    if len(query) < QUERY_MIN:
        raise InvalidQuery(f"the search text needs at least {QUERY_MIN} characters")
    if len(query) > QUERY_MAX:
        raise InvalidQuery(f"the search text may have at most {QUERY_MAX} characters")
    return query


class _TextOnly(HTMLParser):
    """The text of a snippet of HTML: tags and the content of script/style are dropped, line
    breaks and paragraphs become spaces."""

    _BREAKS = frozenset({"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self._BREAKS:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in self._BREAKS:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def clean_description(value: object, limit: int = MAX_DESCRIPTION) -> str:
    """A source's description as plain text for the result row (#135): markup removed, entities
    decoded, control characters and runs of white space turned into single spaces, cut to `limit`
    characters (with an ellipsis). "" for anything that is not text or has no text left. The page
    shows it with textContent only; this is the second line of defence, not the first."""
    if not isinstance(value, str) or not value.strip():
        return ""
    parser = _TextOnly()
    try:
        parser.feed(value)
        parser.close()
    except Exception:  # a hostile snippet must not take the search down
        return ""
    text = html.unescape("".join(parser.parts))
    text = "".join(" " if not (char.isprintable()) else char for char in text)
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def validate_item_id(value: object) -> str:
    """The common shape of an item id (every adapter checks its own, stricter, shape again)."""
    if not isinstance(value, str) or not _ITEM_ID.fullmatch(value) or ".." in value:
        raise InvalidItemId("the item id has the wrong shape")
    return value


@dataclass(frozen=True)
class SourceSpec:
    """A source's paperwork. Every text field must be filled (tests/unit/test_search_registry.py
    refuses an adapter that ships without it)."""

    name: str  # the registry key, [a-z0-9_]+; also the fixtures folder and the app_state key
    label: str  # what the page shows
    homepage: str
    api_docs: str  # where the API we use is documented
    legal_basis: str  # why downloading from here is legal, in one or two sentences
    terms_url: str  # the source's terms of use, or where it says there are none
    rate_limit_per_second: float  # how often this app asks the source, at most
    user_agent: str  # honest: names this project and a contact
    allowed_hosts: tuple[str, ...]  # a download address must end in one of these (host suffix)
    kinds: tuple[str, ...]  # which KINDS this source produces
    default_target: str  # one of TARGETS
    enabled_by_default: bool = True  # YouTube is off until an admin turns it on (#86, Q3)
    burst: int = 2  # how many requests may go out at once before the rate limit bites
    max_hits: int = 500  # the most hits of one search the page may load from this source (#102)
    # Where a result's thumbnail may be fetched from (#135), like `allowed_hosts` (a host and its
    # subdomains), and how often this app may ask for one. Empty = the source has no thumbnails.
    # Thumbnails have their own token bucket: a page of 50 pictures must not hold up a search.
    thumbnail_hosts: tuple[str, ...] = ()
    thumb_rate_limit_per_second: float = 4.0

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z0-9_]+", self.name):
            raise ValueError(f"a source name is [a-z0-9_]+, got {self.name!r}")
        unknown = set(self.kinds) - set(KINDS)
        if unknown or not self.kinds:
            raise ValueError(f"{self.name}: kinds must be some of {KINDS}, got {self.kinds}")
        if self.default_target not in TARGETS:
            raise ValueError(f"{self.name}: default_target must be one of {TARGETS}")
        if self.rate_limit_per_second <= 0:
            raise ValueError(f"{self.name}: rate_limit_per_second must be positive")
        if not 1 <= self.max_hits <= 500:
            raise ValueError(f"{self.name}: max_hits must be 1 to 500")
        if self.thumb_rate_limit_per_second <= 0:
            raise ValueError(f"{self.name}: thumb_rate_limit_per_second must be positive")
        for host in (*self.allowed_hosts, *self.thumbnail_hosts):
            if not host or host != host.lower().strip(".") or "/" in host or ":" in host:
                raise ValueError(f"{self.name}: host {host!r} is not a bare host name")

    def allows_host(self, host: str) -> bool:
        """Is this host one of `allowed_hosts` or a subdomain of one?"""
        host = host.lower().rstrip(".")
        return any(
            host == allowed or host.endswith("." + allowed) for allowed in self.allowed_hosts
        )

    def allows_thumbnail_host(self, host: str) -> bool:
        """Is this host one of `thumbnail_hosts` or a subdomain of one? (The Archive's image
        service redirects to a numbered server of archive.org.)"""
        host = host.lower().rstrip(".")
        return any(host == hosted or host.endswith("." + hosted) for hosted in self.thumbnail_hosts)

    def public_view(self, enabled: bool) -> dict[str, Any]:
        """What the page may know about the source (no secrets, nothing internal)."""
        return {
            "name": self.name,
            "label": self.label,
            "homepage": self.homepage,
            "enabled": enabled,
            "enabled_by_default": self.enabled_by_default,
            "kinds": list(self.kinds),
            "allowed_hosts": list(self.allowed_hosts),
            "default_target": self.default_target,
        }


@dataclass(frozen=True)
class SearchResult:
    """One hit. Everything here came from the source and is untrusted: the page shows it with
    textContent only, and the download goes through `resolve()`, never through `page_url`."""

    source: str
    item_id: str
    title: str
    page_url: str = ""  # the item's page at the source; shown as a link only if its host is allowed
    size_bytes: int | None = None
    duration_s: int | None = None
    kind: str = "direct"
    suggested_target: str = "movies"
    suggested_metadata: Mapping[str, Any] = field(default_factory=dict)
    published: int | None = None  # seconds since the epoch, when the source says
    # The swarm of a torrent, only when the source's own answer states it (#108). 0 is valid:
    # a dead torrent. Anything else odd (negative, bool, text) becomes None, never a warning.
    seeders: int | None = None
    leechers: int | None = None
    # The picture of the hit at the source (#135). Server-side only: `as_dict()` tells the page
    # that there is one (`thumb`), never where; the browser asks `/api/search/thumb` and the
    # server looks the address up here again. Must be https on one of the spec's thumbnail_hosts.
    thumbnail_url: str = ""
    description: str = ""  # plain text (`clean_description`), at most MAX_DESCRIPTION characters

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {self.kind!r}")
        if self.suggested_target not in TARGETS:
            raise ValueError(f"suggested_target must be one of {TARGETS}")
        for name in ("seeders", "leechers"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                object.__setattr__(self, name, None)

    def as_dict(self) -> dict[str, Any]:
        data = {
            "source": self.source,
            "item_id": self.item_id,
            "title": self.title,
            "page_url": self.page_url,
            "size_bytes": self.size_bytes,
            "duration_s": self.duration_s,
            "kind": self.kind,
            "suggested_target": self.suggested_target,
            "suggested_metadata": dict(self.suggested_metadata),
        }
        if self.published is not None:  # a source that does not date its hits adds no key
            data["published"] = self.published
        if self.seeders is not None:
            data["seeders"] = self.seeders
        if self.leechers is not None:
            data["leechers"] = self.leechers
        if self.thumbnail_url:
            data["thumb"] = True
        if self.description:
            data["description"] = self.description
        return data


class SearchList(list):
    """The hits of one page, plus what the adapter knows about the pages after it (#102).

    `more` is True when the source has more hits after this page, False when it has not, and
    None when the adapter cannot tell (the service then takes a full page to mean "maybe more").
    Only the adapter knows: it may have skipped unusable entries of the answer, so the number of
    hits it returns is not the number the source sent.

    `total` (#104) is how many hits the whole query has, only when the source's own answer says so
    (no extra request is ever made to count); None otherwise.
    """

    more: bool | None
    total: int | None

    def __init__(self, items=(), more: bool | None = None, total: int | None = None):
        super().__init__(items)
        self.more = more
        self.total = total


@dataclass(frozen=True)
class DownloadPlan:
    """What `resolve()` hands the server: the one address to fetch, and what to expect."""

    kind: str
    url: str
    title: str
    size_bytes: int | None = None
    extension_hint: str = ""  # "mp4", "mp3", ...: the file name is ours, never the server's

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {self.kind!r}")


@runtime_checkable
class SourceAdapter(Protocol):
    """What the service calls. Both methods run in a worker thread and are given a monotonic
    `deadline` (time.monotonic() value) by which they must return; a slow source raises
    SourceError rather than holding the thread.

    `search()` returns the page of `limit` hits that starts at hit number `offset` (0-based; the
    service only asks for whole pages, so `offset` is a multiple of `limit`). It should return a
    `SearchList` whose `more` says whether a next page exists."""

    spec: SourceSpec

    def search(
        self, query: str, limit: int, deadline: float, offset: int = 0
    ) -> list[SearchResult]: ...

    def resolve(self, item_id: str, deadline: float) -> DownloadPlan: ...
