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

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# What a result is and how it is downloaded: a .torrent file (qBittorrent behind the VPN), a
# plain file over HTTP (the DirectWorker, through the VPN proxy), or a YouTube video (yt-dlp).
KINDS = ("torrent", "direct", "youtube")
# The libraries a result can be filed into. The qBittorrent categories plus the yt-dlp targets.
TARGETS = ("movies", "series", "audiobooks", "music", "podcast", "video")

QUERY_MIN, QUERY_MAX = 2, 120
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
        for host in self.allowed_hosts:
            if not host or host != host.lower().strip(".") or "/" in host or ":" in host:
                raise ValueError(f"{self.name}: allowed host {host!r} is not a bare host name")

    def allows_host(self, host: str) -> bool:
        """Is this host one of `allowed_hosts` or a subdomain of one?"""
        host = host.lower().rstrip(".")
        return any(
            host == allowed or host.endswith("." + allowed) for allowed in self.allowed_hosts
        )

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
    licence: str = ""  # kept in the API, no longer shown (the app is private, #102)
    kind: str = "direct"
    suggested_target: str = "movies"
    suggested_metadata: Mapping[str, Any] = field(default_factory=dict)
    published: int | None = None  # seconds since the epoch, when the source says
    # The swarm of a torrent, only when the source's own answer states it (#108). 0 is valid:
    # a dead torrent. Anything else odd (negative, bool, text) becomes None, never a warning.
    seeders: int | None = None
    leechers: int | None = None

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
            "licence": self.licence,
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
