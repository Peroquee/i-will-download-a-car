"""Fakes for the Mediathek subscription tests (#154): a listing that answers pages like the API
and item makers. No network: the real answers are read from tests/fixtures/search/mediathekview."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from ytp.search.adapters.mediathekview import (
    PAGE_SIZE,
    ProgrammeItem,
    ProgrammePage,
    _programme_item,
)
from ytp.search.base import SourceError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "search" / "mediathekview"
HOST = "https://ctv-videos.daserste.de/int/2026/10/20"  # a host on the adapter's list


def fixture_items(name: str) -> list[ProgrammeItem]:
    """The usable items of a recorded answer (programme_numbered.json, ...)."""
    payload = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return [item for item in map(_programme_item, payload["result"]["results"]) if item is not None]


def make_item(
    api_id: str,
    title: str,
    *,
    topic: str = "Tatort",
    channel: str = "ARD",
    published: int | None = 1_795_000_000,
    duration_s: int | None = 5000,
    hd: str | None = None,
    normal: str | None = None,
    low: str | None = None,
    description: str = "",
) -> ProgrammeItem:
    base = f"{HOST}/{api_id}/{api_id}"
    return ProgrammeItem(
        api_id=api_id,
        channel=channel,
        topic=topic,
        title=title,
        description=description,
        published=published,
        duration_s=duration_s,
        url_hd=base + "_1920x1080.mp4" if hd is None else hd,
        url=base + "_1280x720.mp4" if normal is None else normal,
        url_low=base + "_640x360.mp4" if low is None else low,
        page_url="",
        size_bytes=None,
    )


class FakeClient:
    """What `MediathekClient` offers, over a list of items (newest first). Counts the requests."""

    def __init__(self, items: Iterable[ProgrammeItem] = (), *, total: int | None = None):
        self.items = list(items)
        self.total = total  # None: the number of items
        self.calls: list[tuple[str, str, int]] = []
        self.error: Exception | None = None
        self.hits: dict[str, tuple[str, str]] = {}

    def page(self, topic: str, broadcaster: str, offset: int) -> ProgrammePage:
        self.calls.append((topic, broadcaster, offset))
        if self.error is not None:
            raise self.error
        wanted = [
            item
            for item in self.items
            if not broadcaster or item.channel.casefold() == broadcaster.casefold()
        ]
        raw = wanted[offset : offset + PAGE_SIZE]
        total = len(wanted) if self.total is None else self.total
        return ProgrammePage(tuple(raw), total, len(raw))

    def programme_of(self, item_id: str) -> tuple[str, str] | None:
        return self.hits.get(item_id)


def source_error(message: str = "MediathekView did not answer"):
    from ytp.mediathek_core import MediathekError

    return MediathekError("source", message)


__all__ = ["FakeClient", "SourceError", "fixture_items", "make_item", "source_error"]
