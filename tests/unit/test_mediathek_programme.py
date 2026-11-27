# ruff: noqa: E501
"""The listing of a programme (issue #154): the adapter's `programme()`, the service's token
bucket, the client's error mapping. The answers are the real recorded ones; no network."""

from __future__ import annotations

import json
import time

import pytest

from tests.helpers.app import make_settings
from tests.helpers.mediathek import FIXTURES
from ytp.db import Database
from ytp.mediathek_core import MediathekClient, MediathekError, scan
from ytp.safefetch import Fetched, FetchError
from ytp.search import REGISTRY, AdapterContext
from ytp.search.adapters.mediathekview import (
    API_URL,
    PAGE_SIZE,
    MediathekViewAdapter,
    ProgrammeItem,
    _programme_body,
    usable_address,
)
from ytp.search.base import SourceError
from ytp.search.service import NoSourceEnabled, SearchService, TokenBucket

pytestmark = pytest.mark.security


class FakeFetcher:
    def __init__(self, answer: dict | None = None, error: Exception | None = None):
        self.answer = answer
        self.error = error
        self.calls: list[dict] = []

    def fetch_bytes(self, url: str, **kwargs):
        self.calls.append({"url": url, **kwargs})
        if self.error is not None:
            raise self.error
        body = json.dumps(self.answer, ensure_ascii=False).encode("utf-8")
        return Fetched(url, "application/json", body, len(body))

    def body(self, index: int = -1) -> dict:
        return json.loads(self.calls[index]["body"])


def recorded(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def deadline() -> float:
    return time.monotonic() + 5


def adapter(answer=None, error=None):
    fetcher = FakeFetcher(answer, error)
    return MediathekViewAdapter(AdapterContext(settings=None, fetcher=fetcher)), fetcher


# --- the request -------------------------------------------------------------------------------


def test_a_programme_is_asked_by_topic_and_by_broadcaster_newest_first():
    body = _programme_body("Tatort", "ARD", 100, 50)
    assert body["queries"] == [
        {"fields": ["topic"], "query": "Tatort"},
        {"fields": ["channel"], "query": "ARD"},
    ]
    assert (body["sortBy"], body["sortOrder"], body["future"]) == ("timestamp", "desc", False)
    assert (body["offset"], body["size"]) == (100, 50)
    assert [q["fields"] for q in _programme_body("Tatort", "", 0, 50)["queries"]] == [["topic"]]


def test_programme_sends_the_request_through_the_shared_fetcher_with_the_sources_agent():
    instance, fetcher = adapter(recorded("programme_unnumbered.json"))
    instance.programme("Tatort", "ARD", 50, deadline())
    (call,) = fetcher.calls
    assert call["url"] == API_URL
    assert fetcher.body()["offset"] == 50
    assert fetcher.body()["queries"][1] == {"fields": ["channel"], "query": "ARD"}


def test_the_page_size_is_capped_and_the_offset_never_negative():
    instance, fetcher = adapter(recorded("programme_unnumbered.json"))
    instance.programme("Tatort", "", -5, deadline(), size=500)
    assert (fetcher.body()["offset"], fetcher.body()["size"]) == (0, PAGE_SIZE)


# --- the answer ----------------------------------------------------------------------------------


def test_a_recorded_answer_becomes_items_with_everything_a_subscription_needs():
    instance, _ = adapter(recorded("programme_unnumbered.json"))
    page = instance.programme("Tatort", "ARD", 0, deadline())
    assert page.total == 659
    assert page.raw_count == 8
    assert len(page.items) == 8
    first = page.items[0]
    assert isinstance(first, ProgrammeItem)
    assert (first.topic, first.channel, first.title) == ("Tatort", "ARD", "Schattenkinder")
    assert first.duration_s == 5293
    assert first.published == 1795202100
    assert first.url_hd.endswith("1920x1080-50p-5000kbit.mp4")
    assert first.url_low
    assert len(first.description) <= 200
    assert first.api_id


def test_unusable_hits_are_left_out_but_counted_as_read():
    answer = recorded("programme_unnumbered.json")
    answer["result"]["results"][0] = {"title": ""}
    answer["result"]["results"][1] = "nonsense"
    instance, _ = adapter(answer)
    page = instance.programme("Tatort", "ARD", 0, deadline())
    assert page.raw_count == 8
    assert len(page.items) == 6


@pytest.mark.parametrize(
    "answer",
    [{"result": 3}, {"err": "boom"}, {"result": {"results": "x"}}, [1, 2]],
)
def test_an_answer_this_app_does_not_understand_is_a_source_error(answer):
    instance, _ = adapter(answer)
    with pytest.raises(SourceError):
        instance.programme("Tatort", "", 0, deadline())


def test_a_hostile_hit_cannot_put_markup_or_a_foreign_page_into_an_item():
    answer = recorded("programme_unnumbered.json")
    hit = answer["result"]["results"][0]
    hit["title"] = "<script>alert(1)</script>"
    hit["url_website"] = "https://evil.example/page"
    instance, _ = adapter(answer)
    item = instance.programme("Tatort", "", 0, deadline()).items[0]
    assert item.title == "<script>alert(1)</script>"  # text only: the page and the .nfo escape it
    assert item.page_url == ""  # a host that is not on the list is never kept


def test_programme_of_names_the_programme_of_a_hit_of_a_recent_search():
    instance, _ = adapter(recorded("programme_numbered.json"))
    hits = instance.search("Folge", 8, deadline())
    mine = next(
        h for h in hits if h.title.startswith("Folge 1023: Wenn die Pflicht ruft (S26/E18)")
    )
    assert instance.programme_of(mine.item_id) == ("In aller Freundschaft", "MDR")
    assert instance.programme_of("not an id!") is None
    assert instance.programme_of("A" * 20) is None  # not in the memory


def test_a_movie_hit_has_no_programme():
    answer = recorded("programme_unnumbered.json")
    answer["result"]["results"][0]["topic"] = ""
    instance, _ = adapter(answer)
    hits = instance.search("Tatort", 8, deadline())
    assert instance.programme_of(hits[0].item_id) is None


# --- the address ------------------------------------------------------------------------------------


def test_the_first_usable_address_wins_and_a_refused_host_never_hides_a_good_one():
    bad = "https://evil.example/x.mp4"
    good = "https://ctv-videos.daserste.de/a.mp4"
    assert usable_address([bad, good]) == good
    assert usable_address([good, bad]) == good


@pytest.mark.parametrize(
    "address",
    [
        "http://ctv-videos.daserste.de/a.mp4",
        "https://user:pw@ctv-videos.daserste.de/a.mp4",
        "https://ctv-videos.daserste.de/a.m3u8",
        "https://ctv-videos.daserste.de/page.html",
        "https://evil.example/a.mp4",
        "",
    ],
)
def test_an_address_the_pipeline_must_not_fetch_is_refused_and_no_host_is_added(address):
    with pytest.raises(SourceError):
        usable_address([address])
    with pytest.raises(SourceError):
        usable_address([])


# --- the service: the one request per second ----------------------------------------------------------


class Moments:
    def __init__(self):
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def service(tmp_path):
    database = Database.open(tmp_path / "app.db")
    fetcher = FakeFetcher(recorded("programme_unnumbered.json"))
    svc = SearchService(
        REGISTRY,
        make_settings(tmp_path),
        lambda: database,
        AdapterContext(settings=None, fetcher=fetcher),
    )
    svc.fetcher = fetcher
    yield svc
    database.close()


def test_every_programme_request_takes_a_token_so_one_per_second_holds_for_everybody(service):
    moments = Moments()
    service._buckets["mediathekview"] = TokenBucket(1.0, 1, clock=moments, sleep=moments.sleep)
    for _ in range(4):
        service.programme("mediathekview", "Tatort", "ARD", 0, deadline() + 100)
    assert len(service.fetcher.calls) == 4
    assert moments.slept == pytest.approx([1.0, 1.0, 1.0])  # three waits of a second


def test_a_request_that_cannot_get_a_token_before_its_deadline_is_refused_not_sent(service):
    moments = Moments()
    service._buckets["mediathekview"] = TokenBucket(1.0, 1, clock=moments, sleep=moments.sleep)
    service.programme("mediathekview", "Tatort", "", 0, deadline() + 100)
    with pytest.raises(SourceError, match="too often"):
        service.programme("mediathekview", "Tatort", "", 0, moments.now + 0.5)
    assert len(service.fetcher.calls) == 1


def test_a_switched_off_source_is_not_asked(service):
    service.set_enabled("mediathekview", False)
    with pytest.raises(NoSourceEnabled):
        service.programme("mediathekview", "Tatort", "", 0, deadline())
    assert service.fetcher.calls == []


# --- the client and the scan ------------------------------------------------------------------------------


def test_the_client_turns_source_problems_into_one_error_kind_with_a_safe_message(service):
    client = MediathekClient(service)
    service.fetcher.error = FetchError("network", "mediathekviewweb.de could not be reached")
    with pytest.raises(MediathekError) as caught:
        client.page("Tatort", "", 0)
    assert caught.value.kind == "source"
    service.set_enabled("mediathekview", False)
    with pytest.raises(MediathekError) as off:
        client.page("Tatort", "", 0)
    assert off.value.kind == "unavailable"


def test_scan_reads_pages_until_the_end_and_keeps_only_the_programme():
    from tests.helpers.mediathek import FakeClient, make_item

    items = [make_item(f"i{n:07d}", f"Folge {n}", published=2_000_000 - n) for n in range(120)]
    items.insert(3, make_item("other000", "Anderes", topic="Tatort - Hintergrund"))
    client = FakeClient(items)
    found = scan(client, "Tatort", "", max_pages=10)
    assert found.complete
    assert found.pages == 3
    assert len(found.items) == 120
    assert found.total == 121
    assert found.oldest == 2_000_000 - 119
    assert [call[2] for call in client.calls] == [0, 50, 100]


def test_scan_stops_at_the_page_cap_and_says_it_is_not_complete():
    from tests.helpers.mediathek import FakeClient, make_item

    client = FakeClient([make_item(f"j{n:07d}", f"F{n}") for n in range(200)])
    found = scan(client, "Tatort", "", max_pages=2)
    assert not found.complete
    assert found.pages == 2
    assert len(found.items) == 100
