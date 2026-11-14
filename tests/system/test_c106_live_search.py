"""The search sources against their real APIs (issue #106, the nightly network run). Needs internet.

    YTP_NETWORK_TESTS=1 pytest tests/system/test_c106_live_search.py

The unit tests read recorded answers (`tests/fixtures/search/`). This is what they cannot say: that
each source still answers in the shape its adapter parses, and that the pinned address rules still
fit what it sends. One search per source, and one lookup (`resolve`, a metadata request, never a
download) for the sources whose hits become a plan. Nothing is downloaded and the run goes out
through the machine's own address, so the torrent source (off by default, and the one that needs the
VPN) is not part of it. The sources are asked one after the other, each within its own rate limit
(`SourceSpec.rate_limit_per_second`), once per run: this is gentle on purpose.
"""

from __future__ import annotations

import os
import time

import pytest

from ytp.safefetch import SafeFetcher
from ytp.search import REGISTRY, AdapterContext
from ytp.search.base import DownloadPlan, SearchResult

pytestmark = [
    pytest.mark.network,
    pytest.mark.nightly,
    pytest.mark.skipif(
        os.environ.get("YTP_NETWORK_TESTS") != "1",
        reason="set YTP_NETWORK_TESTS=1 (needs internet)",
    ),
]

# One query per source: something every one of them has. (name, query, whether a lookup is made)
SOURCES = {
    "internet_archive": ("big buck bunny", True),
    "mediathekview": ("tagesschau", False),
    "librivox": ("pride and prejudice", True),
    "wikimedia_commons": ("big buck bunny", False),
}
TIMEOUT = 40.0  # seconds a source may take (the service allows 15; this is a nightly run)


def _adapter(name: str):
    source = next(item for item in REGISTRY if item.spec.name == name)
    return source.factory(AdapterContext(settings=None, fetcher=SafeFetcher()))


@pytest.fixture(autouse=True)
def _gentle():
    """A short pause between two tests, on top of each source's own rate limit."""
    yield
    time.sleep(2)


def test_every_source_of_this_test_is_in_the_registry():
    names = {item.spec.name for item in REGISTRY}
    assert set(SOURCES) <= names, set(SOURCES) - names


@pytest.mark.parametrize("name", sorted(SOURCES))
def test_a_real_search_gives_hits_in_the_expected_shape(name):
    query, _ = SOURCES[name]
    adapter = _adapter(name)
    hits = adapter.search(query, 10, time.monotonic() + TIMEOUT)
    assert hits, f"{name} found nothing for {query!r}: has its API changed?"
    for hit in hits:
        assert isinstance(hit, SearchResult)
        assert hit.source == name
        assert hit.item_id, hit
        assert hit.title.strip(), hit
        assert hit.kind in adapter.spec.kinds, hit
        assert not hit.page_url or hit.page_url.startswith("https://"), hit.page_url


@pytest.mark.parametrize("name", sorted(n for n, (_, lookup) in SOURCES.items() if lookup))
def test_a_hit_of_a_real_search_resolves_to_a_download_plan(name):
    query, _ = SOURCES[name]
    adapter = _adapter(name)
    hits = adapter.search(query, 5, time.monotonic() + TIMEOUT)
    assert hits, f"{name} found nothing for {query!r}"
    time.sleep(1.5)  # the lookup shares the source's rate limit with the search
    plan = adapter.resolve(hits[0].item_id, time.monotonic() + TIMEOUT)
    assert isinstance(plan, DownloadPlan)
    assert plan.kind in adapter.spec.kinds, plan
    host = plan.url.split("/")[2]
    assert adapter.spec.allows_host(host), f"{name}: the plan points at {host}, not an allowed host"
