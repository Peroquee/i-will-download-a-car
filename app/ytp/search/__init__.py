"""The registry of search sources (issue #87, overview #86).

`REGISTRY` is the complete, fixed list of sources this app can search. Adding one is a code
change: an adapter module in `ytp.search.adapters`, its `SourceSpec` (the paperwork) and an
entry here, reviewed against docs/search.md. Nothing can add a source at runtime; `SEARCH_SOURCES`
in .env and the admin's switches can only choose among these.

tests/unit/test_search_registry.py checks that every adapter module is registered, that every
spec is complete and that every source has a fixtures folder (tests never use the network).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .adapters import internet_archive as _internet_archive
from .adapters import librivox as _librivox
from .adapters import mediathekview as _mediathekview
from .adapters import piratebay as _piratebay
from .adapters import podcastindex as _podcastindex
from .adapters import wikimedia_commons as _wikimedia_commons
from .adapters import youtube as _youtube
from .base import SourceAdapter, SourceSpec


@dataclass(frozen=True)
class AdapterContext:
    """What an adapter is built from: the settings and the ONE way out to the internet."""

    settings: Any  # ytp.config.Settings (no import: config imports this package)
    fetcher: Any  # ytp.safefetch.SafeFetcher through the VPN proxy


@dataclass(frozen=True)
class RegisteredSource:
    spec: SourceSpec
    factory: Callable[[AdapterContext], SourceAdapter]
    # Why the source cannot be used right now, or None (#136): `unavailable(settings)` returns a
    # short machine reason such as "api_key_missing". An unavailable source is listed, greyed out
    # with that reason, never asked and cannot be switched on; it is never an error.
    unavailable: Callable[[Any], str | None] | None = None


# In registration order, which is also the order on the page. #92 Internet Archive, #93
# MediathekView, #94 YouTube (off by default), #98 LibriVox, #99 Wikimedia Commons,
# The Pirate Bay (off by default; for testing, legal content only).
REGISTRY: tuple[RegisteredSource, ...] = (
    RegisteredSource(spec=_internet_archive.SPEC, factory=_internet_archive.InternetArchiveAdapter),
    RegisteredSource(spec=_mediathekview.SPEC, factory=_mediathekview.build),
    RegisteredSource(spec=_youtube.SPEC, factory=_youtube.make_adapter),
    RegisteredSource(spec=_librivox.SPEC, factory=_librivox.build),
    RegisteredSource(
        spec=_wikimedia_commons.SPEC, factory=_wikimedia_commons.WikimediaCommonsAdapter
    ),
    # #136 Podcast Index: shows and their episodes; unavailable until the owner sets the API key.
    RegisteredSource(
        spec=_podcastindex.SPEC,
        factory=_podcastindex.build,
        unavailable=_podcastindex.unavailable,
    ),
    # Testing only, off by default. ONLY legal content may be downloaded through it.
    RegisteredSource(spec=_piratebay.SPEC, factory=_piratebay.build),
)


def names(registry: tuple[RegisteredSource, ...] = REGISTRY) -> tuple[str, ...]:
    return tuple(entry.spec.name for entry in registry)


def find(name: str, registry: tuple[RegisteredSource, ...] = REGISTRY) -> RegisteredSource | None:
    for entry in registry:
        if entry.spec.name == name:
            return entry
    return None
