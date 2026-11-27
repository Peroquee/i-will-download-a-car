"""A Mediathek subscription against the real API, for one small programme (issue #154).

    YTP_NETWORK_TESTS=1 pytest tests/system/test_c154_mediathek_subscription.py
    YTP_MEDIATHEK_TOPIC="Tatort" YTP_MEDIATHEK_BROADCASTER="ARD"   # optional: another programme

What the unit tests (recorded answers) cannot say: that the real API still answers a topic query
combined with a broadcaster query, that the exact-topic rule fits what it returns, that the
filters leave real audio-description twins out, and that one request per second is kept. Nothing
is downloaded and nothing is written outside a temporary database: the subscription is made with
`mode="new"`, the poll finds nothing new, and the requests are counted and timed. A handful of
requests in all; gentle on purpose.
"""

from __future__ import annotations

import os
import time

import pytest

from ytp import accounts, mediathek_subscriptions
from ytp.db import Database
from ytp.mediathek_core import MediathekClient, Queuer, scan
from ytp.mediathek_match import Filters, belongs, judge
from ytp.mediathek_poller import MediathekPoller
from ytp.mediathek_service import MediathekService
from ytp.poll_schedule import local_zone
from ytp.safefetch import SafeFetcher
from ytp.search import REGISTRY, AdapterContext
from ytp.search.service import SearchService

TOPIC = os.environ.get("YTP_MEDIATHEK_TOPIC", "Tatort")
BROADCASTER = os.environ.get("YTP_MEDIATHEK_BROADCASTER", "ARD")

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs internet)",
    ),
]


class CountingFetcher(SafeFetcher):
    """The real fetcher that remembers when each request started."""

    def __init__(self):
        super().__init__()
        self.starts: list[float] = []

    def fetch_bytes(self, *args, **kwargs):
        self.starts.append(time.monotonic())
        return super().fetch_bytes(*args, **kwargs)


@pytest.fixture
def world(tmp_path):
    from tests.helpers.app import make_settings

    db = Database.open(tmp_path / "app.db")
    fetcher = CountingFetcher()
    service = SearchService(
        REGISTRY,
        make_settings(tmp_path),
        lambda: db,
        AdapterContext(settings=None, fetcher=fetcher),
    )
    client = MediathekClient(service)
    queuer = Queuer(db, local_zone())
    yield db, client, queuer, fetcher
    db.close()


def test_the_real_listing_of_a_programme_is_exact_and_filtered(world):
    _, client, _, _ = world
    found = scan(client, TOPIC, BROADCASTER, max_pages=2)
    assert found.items, f"nothing for {TOPIC!r} on {BROADCASTER!r}: has the API changed?"
    assert found.total
    assert found.total >= len(found.items)
    for item in found.items:
        assert belongs(item, TOPIC, BROADCASTER), (item.topic, item.channel)
        assert (item.api_id and item.title and item.url_hd) or item.url or item.url_low
    kept = [item for item in found.items if judge(item, Filters()) is None]
    assert kept, "the filters left nothing: are the default word lists too greedy?"
    for item in kept:
        assert "audiodeskription" not in item.title.casefold()


def test_subscribing_polling_and_the_request_rate_against_the_real_api(world):
    db, client, queuer, fetcher = world
    service = MediathekService(db, client, queuer)
    alice = accounts.create_with_hash(db, "alice", "x", "user")
    made = service.subscribe(
        TOPIC,
        BROADCASTER,
        filters=Filters(),
        quality="hd",
        mode="new",
        poll_minutes=None,
        account_id=alice.id,
    )
    assert made.created
    assert made.run is None
    sub = made.subscription
    known = mediathek_subscriptions.counts(db, sub.id)
    assert known["skipped"] > 0
    assert known["queued"] == 0
    poller = MediathekPoller(db, client, None, queuer, poll_minutes=360, zone=local_zone())
    before = len(fetcher.starts)
    queued = poller.poll(mediathek_subscriptions.get(db, sub.id))
    assert queued == 0, "a poll right after subscribing must find nothing new"
    assert len(fetcher.starts) - before == 1  # one request in the common case
    gaps = [b - a for a, b in zip(fetcher.starts, fetcher.starts[1:], strict=False)]
    assert all(gap >= 0.95 for gap in gaps), gaps  # one request per second, also for the poller
