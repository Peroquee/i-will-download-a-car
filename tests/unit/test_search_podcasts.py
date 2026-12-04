"""Podcasts in the search (issue #136): the subscribe route, the episodes, the episode download, the
source without a key and the artwork. Fake sources and fake fetchers; nothing touches the network,
and every key in this file is a made-up value."""

# ruff: noqa: E501

from __future__ import annotations

import json
import time
from urllib.parse import urlsplit

import pytest

from tests.helpers.accounts_app import add_account, client_for
from tests.helpers.accounts_app import running as auth_running
from tests.helpers.app import started_client, stop_download_workers
from tests.helpers.fake_search import (
    PODCAST_FEED,
    SECOND_FEED,
    FakeAdapter,
    context,
    fake_registry,
    podcast_hit,
    podcasts_adapter,
    result,
    spec_for,
)
from tests.helpers.images import png
from tests.unit.test_podcasts import item, rss
from tests.unit.test_safefetch import PUBLIC, Server, World
from ytp import accounts, jobs
from ytp.channels import Channel
from ytp.podcasts import PodcastFeedClient
from ytp.safefetch import Fetched, FetchError, SafeFetcher
from ytp.search.adapters import podcastindex as pi
from ytp.search.base import SearchResult
from ytp.search.service import SearchService
from ytp.thumbs import ThumbCache, ThumbMiss, ThumbService

CHANNEL = "UC" + "a" * 22
KEY = "FAKEKEY12345"
SECRET = "fake-secret-$#^value"
SHOW = "7001"

FEED_XML = rss(
    item(
        "one", "Episode One", "Tue, 03 Nov 2026 10:00:00 +0000", "https://media.example.org/one.mp3"
    ),
    item(
        "two", "Episode Two", "Mon, 02 Nov 2026 10:00:00 +0000", "https://media.example.org/two.mp3"
    ),
    title="The Fake Hour",
)


class FeedFetcher:
    """The podcast feed's fetcher: the same RSS for every address; a log of the calls."""

    def __init__(self, feed: bytes = FEED_XML, error: Exception | None = None):
        self.feed = feed
        self.error = error
        self.calls: list[str] = []

    def fetch_bytes(self, url, *, kind, max_bytes, **options):
        self.calls.append(f"{kind} {url}")
        if self.error is not None:
            raise self.error
        if kind == "feed":
            return Fetched(str(url), "application/rss+xml", self.feed, len(self.feed))
        raise FetchError("not_found", "no picture here")


class ChannelStandIn:
    """What `ChannelResolver.resolve` gives: the channel of an id, without yt-dlp."""

    def __init__(self):
        self.asked: list[str] = []

    async def resolve(self, ref):
        self.asked.append(ref.value)
        return Channel(ref.value, "Fake Channel", None)


def wire(client, *adapters, feed: FeedFetcher | None = None, clock=None):
    """Replace the app's search with fake sources, its feed client and its channel lookup."""
    app = client.app
    options = {} if clock is None else {"clock": clock}
    service = SearchService(
        fake_registry(*adapters),
        app.state.settings,
        lambda: app.state.db,
        context(),
        **options,
    )
    app.state.search = service
    fetcher = feed or FeedFetcher()
    feeds = PodcastFeedClient(fetcher)
    app.state.podcast_feeds = feeds
    app.state.podcast_worker.feeds = feeds
    # No episode is really downloaded here: a worker that picked a job up (and failed on the fake
    # feed fetcher) would make the job "failed", and a failed one is queued again, not a duplicate.
    app.state.podcast_worker.run_one = lambda: False
    app.state.podcast_poller.feeds = feeds
    app.state.channels = ChannelStandIn()
    return service, fetcher


def youtube_source(channel_id: str = CHANNEL) -> FakeAdapter:
    return FakeAdapter(
        spec_for("youtube", kinds=("youtube",), default_target="video"),
        results=[
            result(
                "youtube",
                "vid1",
                title="A video",
                kind="youtube",
                suggested_target="video",
                suggested_metadata={"channel": "Fake Channel"},
                channel_id=channel_id,
            )
        ],
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    # The real worker threads must not claim a test's job: a job that a worker failed is queued
    # again (201) instead of being a duplicate (200), which made the download test flaky.
    stop_download_workers(monkeypatch)
    client = started_client(tmp_path)
    yield client
    client.__exit__(None, None, None)


def search(client, source="podcastindex"):
    return client.post("/api/search", json={"query": "anything", "sources": [source]})


def subscribe(client, item_id=SHOW, source="podcastindex", **body):
    return client.post("/api/search/subscribe", json={"source": source, "item_id": item_id, **body})


def episodes(client, offset=0, limit=5, item_id=SHOW, source="podcastindex"):
    return client.post(
        "/api/search/episodes",
        json={"source": source, "item_id": item_id, "offset": offset, "limit": limit},
    )


def episode_download(client, item_id, source="podcastindex", **body):
    return client.post(
        "/api/search/episode-download", json={"source": source, "item_id": item_id, **body}
    )


# --- what the page is told ------------------------------------------------------------------------------


def test_a_podcast_hit_can_be_subscribed_and_opened_and_never_shows_the_feed(client):
    wire(client, podcasts_adapter())
    body = search(client).json()
    first = body["results"][0]
    assert first["kind"] == "podcast"
    assert first["subscribe"] == "podcast"
    assert first["episodes"] is True
    assert first["subscribed"] is False
    assert first["thumb"] is True
    assert first["episode_count"] == 30
    text = json.dumps(body)
    assert "feeds.example.org" not in text
    assert "img.pics.example" not in text


def test_a_hit_with_an_unusable_feed_cannot_be_subscribed(client):
    adapter = podcasts_adapter()
    adapter.results = [
        podcast_hit("7101", "Bad scheme", "javascript:alert(1)"),
        podcast_hit("7102", "Login", "https://user:pw@feeds.example.org/f.xml"),
        podcast_hit("7103", "Empty", ""),
        podcast_hit("7104", "Good", "https://feeds.example.org/good.xml"),
    ]
    wire(client, adapter)
    flags = {hit["item_id"]: hit.get("subscribe") for hit in search(client).json()["results"]}
    assert flags == {"7101": None, "7102": None, "7103": None, "7104": "podcast"}


@pytest.mark.real_auth
def test_subscribed_is_the_askers_own_state_not_a_shared_one(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, podcasts_adapter())
        alice = add_account(base, "alice")
        boss = client_for(base, "boss")
        other = client_for(base, alice)
        assert search(boss).json()["results"][0]["subscribed"] is False
        assert subscribe(boss, name="Folder").status_code == 201
        assert search(boss).json()["results"][0]["subscribed"] is True
        assert search(other).json()["results"][0]["subscribed"] is False  # same cached hits
        assert search(boss).json()["results"][1]["subscribed"] is False
        assert subscribe(other).status_code == 200  # joins the existing subscription
        assert search(other).json()["results"][0]["subscribed"] is True


@pytest.mark.real_auth
def test_following_a_channel_marks_the_video_hit_as_subscribed(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, youtube_source())
        boss = client_for(base, "boss")
        hit = search(boss, "youtube").json()["results"][0]
        assert hit["subscribe"] == "channel"
        assert hit["subscribed"] is False
        assert "episodes" not in hit
        assert "subscription_id" not in hit
        made = subscribe(boss, "vid1", "youtube")
        assert made.status_code == 201
        followed = search(boss, "youtube").json()["results"][0]
        assert followed["subscribed"] is True
        # the subscription, so the dialog can show its run (#144); never the channel id
        assert followed["subscription_id"] == made.json()["id"]
        assert "channel_id" not in followed
        assert "channel_id" not in json.dumps(followed)


@pytest.mark.real_auth
def test_only_a_follower_is_told_the_subscription_of_a_video_hit(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, youtube_source())
        alice = add_account(base, "alice")
        boss = client_for(base, "boss")
        other = client_for(base, alice)
        search(boss, "youtube")
        assert subscribe(boss, "vid1", "youtube").status_code == 201
        mine = search(boss, "youtube").json()["results"][0]
        theirs = search(other, "youtube").json()["results"][0]  # same cached hit
        assert mine["subscription_id"] > 0
        assert theirs["subscribed"] is False
        assert "subscription_id" not in theirs


def test_a_video_without_a_real_channel_id_has_no_subscribe_action(client):
    wire(client, youtube_source("not-a-channel"))
    assert "subscribe" not in search(client, "youtube").json()["results"][0]
    wire(client, youtube_source(""))
    assert "subscribe" not in search(client, "youtube").json()["results"][0]


# --- subscribing to a podcast ---------------------------------------------------------------------------


def test_subscribing_a_hit_makes_the_same_subscription_as_the_podcast_route(client):
    _service, feeds = wire(client, podcasts_adapter())
    search(client)
    answer = subscribe(client, name="My Folder", backfill=3)
    assert answer.status_code == 201
    made = answer.json()
    direct = client.post(
        "/api/podcasts", json={"feed": SECOND_FEED, "name": "Direct", "backfill": 3}
    )
    assert direct.status_code == 201
    assert set(made) == set(direct.json())  # the same answer, from the same code
    assert made["duplicate"] is False
    assert made["following"] is True
    assert made["feed_url"] == PODCAST_FEED
    assert made["backfill"] == 3
    listed = client.get("/api/podcasts").json()["podcasts"]
    assert {p["feed_url"] for p in listed} == {PODCAST_FEED, SECOND_FEED}
    # the feed was read through the podcast feed client, the address came from the server
    assert f"feed {PODCAST_FEED}" in feeds.calls


def test_subscribing_twice_is_a_duplicate_like_everywhere(client):
    wire(client, podcasts_adapter())
    search(client)
    assert subscribe(client).status_code == 201
    again = subscribe(client)
    assert again.status_code == 200
    assert again.json()["duplicate"] is True


def test_a_hit_that_was_not_listed_or_is_forgotten_is_a_404_and_nothing_is_read(client):
    now = [0.0]
    _service, feeds = wire(client, podcasts_adapter(), clock=lambda: now[0])
    assert subscribe(client).status_code == 404  # never listed
    search(client)
    assert subscribe(client, "9999").status_code == 404  # another id
    assert subscribe(client, SHOW, "nope").status_code == 404  # another source
    assert subscribe(client, "../x").status_code == 404  # wrong shape
    now[0] += 3601.0  # the index keeps a hit for an hour
    assert subscribe(client).status_code == 404
    assert feeds.calls == []


def test_the_browser_cannot_name_a_feed_or_a_channel_and_options_are_checked(client):
    _service, feeds = wire(client, podcasts_adapter())
    search(client)
    for body in (
        {"feed": "http://127.0.0.1/x"},
        {"channel": CHANNEL},
        {"url": "https://evil.example/f.xml"},
    ):
        assert subscribe(client, **body).status_code == 422
    assert subscribe(client, backfill=21).status_code == 422  # a podcast: 0 to 20
    assert subscribe(client, backfill=-1).status_code == 422
    assert subscribe(client, backfill="3").status_code == 422
    assert subscribe(client, target="podcast").status_code == 422  # a channel's options
    assert subscribe(client, audio_only=True).status_code == 422
    assert subscribe(client, max_height=720).status_code == 422
    assert subscribe(client, name="a/b").status_code == 422  # a name is one safe path component
    assert feeds.calls == []


def test_a_feed_that_fails_is_reported_like_the_podcast_route_and_stores_nothing(client):
    _service, _feeds = wire(
        client,
        podcasts_adapter(),
        feed=FeedFetcher(error=FetchError("blocked", "the address points into a private network")),
    )
    search(client)
    answer = subscribe(client)
    assert answer.status_code == 403
    assert answer.json()["kind"] == "feed_blocked"
    assert client.get("/api/podcasts").json()["podcasts"] == []


def test_the_podcast_limit_is_the_same_409(client, monkeypatch):
    from ytp import podcast_subscriptions

    monkeypatch.setattr(podcast_subscriptions, "MAX_PODCASTS", 1)
    wire(client, podcasts_adapter())
    search(client)
    assert subscribe(client).status_code == 201
    over = subscribe(client, "7002")
    assert over.status_code == 409
    assert "At most 1 podcasts" in over.json()["detail"]


@pytest.mark.real_auth
def test_the_routes_are_for_signed_in_accounts(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, podcasts_adapter())
        anonymous = client_for(base, None)
        assert subscribe(anonymous).status_code in {401, 403}
        assert episodes(anonymous).status_code in {401, 403}
        assert episode_download(anonymous, "7001:1").status_code in {401, 403}


# --- subscribing to a channel ---------------------------------------------------------------------------


def test_subscribing_to_a_channel_from_a_video_hit_uses_the_channel_route(client):
    wire(client, youtube_source())
    search(client, "youtube")
    answer = subscribe(
        client,
        "vid1",
        "youtube",
        name="Fake Channel",
        backfill=2,
        target="podcast",
        audio_only=True,
    )
    assert answer.status_code == 201
    made = answer.json()
    assert made["channel_id"] == CHANNEL
    assert made["duplicate"] is False
    assert client.app.state.channels.asked == [CHANNEL]  # the id came from the server
    listed = client.get("/api/subscriptions").json()["subscriptions"]
    assert [s["channel_id"] for s in listed] == [CHANNEL]
    assert listed[0]["target"] == "podcast"
    assert listed[0]["audio_only"] is True
    # the answer has the shape of POST /api/subscriptions, with the id the page needs (#144)
    assert made["id"] == listed[0]["id"]
    for key in ("channel_id", "channel_name", "target", "audio_only", "backfill", "max_height"):
        assert made[key] == listed[0][key], key
    assert made["following"] is True
    assert subscribe(client, "vid1", "youtube").status_code == 200  # again: the same one


def test_the_channel_options_are_those_of_the_subscription_route(client):
    wire(client, youtube_source())
    search(client, "youtube")
    assert (
        subscribe(client, "vid1", "youtube", audio_only=True).status_code == 422
    )  # video + audio only
    assert subscribe(client, "vid1", "youtube", backfill=16).status_code in {422}
    assert subscribe(client, "vid1", "youtube", max_height="tall").status_code == 400
    assert client.get("/api/subscriptions").json()["subscriptions"] == []


@pytest.mark.real_auth
def test_choosing_a_resolution_needs_the_same_right_as_on_the_subscription_pages(tmp_path):
    with auth_running(tmp_path) as base:
        wire(base, youtube_source())
        alice = add_account(base, "alice")
        accounts.set_resolution_settings(base.app.state.db, alice.id, can_set_resolution=False)
        boss, other = client_for(base, "boss"), client_for(base, alice)
        search(other, "youtube")
        denied = subscribe(other, "vid1", "youtube", max_height=720)
        assert denied.status_code == 403
        search(boss, "youtube")
        assert subscribe(boss, "vid1", "youtube", max_height=720).status_code == 201


# --- the episodes ----------------------------------------------------------------------------------------


def test_the_first_five_episodes_then_twenty_more_then_the_rest(client):
    adapter = podcasts_adapter()
    wire(client, adapter)
    search(client)
    first = episodes(client, 0, 5)
    assert first.status_code == 200
    body = first.json()
    assert [e["item_id"] for e in body["episodes"]] == [f"{SHOW}:{n}" for n in range(1, 6)]
    assert body["more"] is True
    more = episodes(client, 5, 20).json()
    assert [e["item_id"] for e in more["episodes"]] == [f"{SHOW}:{n}" for n in range(6, 26)]
    assert more["more"] is True
    last = episodes(client, 25, 20).json()
    assert [e["item_id"] for e in last["episodes"]] == [f"{SHOW}:{n}" for n in range(26, 31)]
    assert last["more"] is False
    assert adapter.episode_calls == [(SHOW, 0, 5), (SHOW, 5, 20), (SHOW, 25, 20)]


def test_an_episode_shows_what_the_page_needs_and_nothing_else(client):
    wire(client, podcasts_adapter())
    search(client)
    episode = episodes(client).json()["episodes"][0]
    assert episode == {
        "source": "podcastindex",
        "item_id": f"{SHOW}:1",
        "title": f"Episode 1 of {SHOW}",
        "kind": "episode",
        "size_bytes": 1_000_001,
        "duration_s": 601,
        "published": 1763000000 - 86400,
        "description": "Notes of episode 1.",
        "thumb": True,
    }


def test_the_same_page_is_asked_once_in_ten_minutes_and_the_source_bucket_is_used(client):
    adapter = podcasts_adapter()
    service, _ = wire(client, adapter)
    search(client)
    episodes(client)
    episodes(client)
    assert adapter.episode_calls == [(SHOW, 0, 5)]
    taken = service._buckets["podcastindex"]
    assert taken._tokens < taken._burst


@pytest.mark.parametrize(
    ("offset", "limit"),
    [(0, 7), (0, 0), (0, 25), (-1, 5), (90, 20), (100, 5), (0, "5")],
)
def test_only_the_two_page_sizes_and_at_most_100_episodes_are_allowed(client, offset, limit):
    adapter = podcasts_adapter()
    wire(client, adapter)
    search(client)
    assert episodes(client, offset, limit).status_code == 422
    assert adapter.episode_calls == []


def test_episodes_of_an_unknown_forgotten_or_wrong_hit_are_a_404(client):
    now = [0.0]
    wire(client, podcasts_adapter(), youtube_source(), clock=lambda: now[0])
    assert episodes(client).status_code == 404  # never listed
    search(client)
    assert episodes(client, item_id="9999").status_code == 404
    assert episodes(client, source="nope").status_code == 404
    assert episodes(client, item_id="../1").status_code == 404
    now[0] += 3601.0
    assert episodes(client).status_code == 404


def test_a_hit_of_a_source_without_episodes_has_none(client):
    wire(client, youtube_source())
    search(client, "youtube")
    assert episodes(client, item_id="vid1", source="youtube").status_code == 404


def test_a_failing_source_is_a_502_with_its_safe_message(client):
    from ytp.search.base import SourceError

    adapter = podcasts_adapter()
    adapter.episode_error = SourceError("the Podcast Index refused the API key")
    wire(client, adapter)
    search(client)
    answer = episodes(client)
    assert answer.status_code == 502
    assert answer.json()["detail"] == "the Podcast Index refused the API key"


def test_too_many_requests_of_one_account_are_a_429(client, monkeypatch):
    from ytp.search import service as service_module

    adapter = podcasts_adapter()
    wire(client, adapter)
    search(client)
    monkeypatch.setattr(service_module, "MAX_RESOLVING_PER_ACCOUNT", 0)  # none may be in flight
    assert episodes(client).status_code == 429
    assert adapter.episode_calls == []


# --- downloading one episode ------------------------------------------------------------------------------


def listed_with_feed_guids(client):
    wire(client, podcasts_adapter(real_guids=("one", "two")))
    search(client)
    episodes(client)  # the episodes of the show are listed (and indexed) now


def test_an_episode_is_downloaded_through_the_podcast_flow(client):
    listed_with_feed_guids(client)
    answer = episode_download(client, f"{SHOW}:1")
    assert answer.status_code == 201
    body = answer.json()
    assert body["type"] == "podcast"
    assert body["duplicate"] is False
    again = episode_download(client, f"{SHOW}:1")
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["id"] == body["id"]


def test_a_finished_episode_asks_first_and_is_queued_again_only_when_the_person_says_yes(client):
    """#138: the same answer and the same field as every other route."""
    listed_with_feed_guids(client)
    first = episode_download(client, f"{SHOW}:1").json()
    db = client.app.state.db
    assert jobs.transition(db, first["id"], "done", expected=("queued",))
    asked = episode_download(client, f"{SHOW}:1")
    assert asked.status_code == 200
    assert asked.json()["duplicate"] is True
    assert asked.json()["can_redownload"] is True
    assert asked.json()["status"] == "done"
    yes = episode_download(client, f"{SHOW}:1", redownload=True)
    assert yes.status_code == 201, yes.text
    assert (yes.json()["id"], yes.json()["status"], yes.json()["duplicate"]) == (
        first["id"], "queued", False,
    )  # fmt: skip
    # a waiting one is never started a second time, whatever is asked
    again = episode_download(client, f"{SHOW}:1", redownload=True)
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["can_redownload"] is False


def test_the_input_pages_episode_route_asks_the_same_way(client):
    listed_with_feed_guids(client)
    probe = client.post("/api/podcasts/probe", json={"feed": PODCAST_FEED}).json()
    key = next(e["key"] for e in probe["episodes"] if e["title"] == "Episode One")
    body = {"feed": PODCAST_FEED, "key": key}
    first = client.post("/api/podcasts/episode", json=body).json()
    assert jobs.transition(client.app.state.db, first["id"], "done", expected=("queued",))
    asked = client.post("/api/podcasts/episode", json=body)
    assert (asked.status_code, asked.json()["can_redownload"]) == (200, True)
    yes = client.post("/api/podcasts/episode", json={**body, "redownload": True})
    assert (yes.status_code, yes.json()["status"], yes.json()["duplicate"]) == (
        201,
        "queued",
        False,
    )


def test_it_is_the_same_job_as_the_input_pages_for_the_same_episode(client):
    listed_with_feed_guids(client)
    probe = client.post("/api/podcasts/probe", json={"feed": PODCAST_FEED}).json()
    key = next(e["key"] for e in probe["episodes"] if e["title"] == "Episode One")
    direct = client.post("/api/podcasts/episode", json={"feed": PODCAST_FEED, "key": key})
    assert direct.status_code == 201
    from_search = episode_download(client, f"{SHOW}:1")
    assert from_search.status_code == 200  # already queued by the input page's call
    assert from_search.json()["duplicate"] is True
    assert from_search.json()["id"] == direct.json()["id"]


def test_an_episode_the_feed_does_not_list_any_more_is_a_clear_404(client):
    listed_with_feed_guids(client)
    answer = episode_download(client, f"{SHOW}:3")  # a "ghost" guid: only the directory knows it
    assert answer.status_code == 404
    assert "not in the feed" in answer.json()["detail"]


def test_a_show_is_no_episode_and_an_unknown_episode_is_a_404(client):
    listed_with_feed_guids(client)
    assert episode_download(client, SHOW).status_code == 404  # a show, not an episode
    assert episode_download(client, f"{SHOW}:99").status_code == 404
    assert episode_download(client, f"{SHOW}:1", source="nope").status_code == 404
    assert episode_download(client, "../1:1").status_code == 404


def test_the_browser_cannot_name_a_file_or_a_feed_for_an_episode(client):
    listed_with_feed_guids(client)
    for body in ({"url": "https://evil.example/a.mp3"}, {"feed": PODCAST_FEED}, {"key": "a" * 40}):
        assert episode_download(client, f"{SHOW}:1", **body).status_code == 422


def test_the_episode_of_a_forgotten_listing_is_a_404(client):
    now = [0.0]
    wire(client, podcasts_adapter(real_guids=("one", "two")), clock=lambda: now[0])
    search(client)
    episodes(client)
    now[0] += 3601.0
    assert episode_download(client, f"{SHOW}:1").status_code == 404


# --- the source without a key ---------------------------------------------------------------------------


def real_sources(client):
    return {s["name"]: s for s in client.get("/api/search/sources").json()["sources"]}


def test_without_a_key_the_source_is_listed_as_unavailable_and_the_app_starts(client):
    view = real_sources(client)["podcastindex"]
    assert view["enabled"] is False
    assert view["available"] is False
    assert view["unavailable_reason"] == "api_key_missing"
    assert (
        real_sources(client)["internet_archive"].get("available") is None
    )  # the rest is as before
    assert "podcastindex" not in client.app.state.search.enabled_names()


def test_an_unavailable_source_is_never_asked_and_cannot_be_switched_on(client):
    answer = client.post("/api/search", json={"query": "linux", "sources": ["podcastindex"]})
    assert answer.status_code == 503  # nothing to ask: not an error of the source
    switch = client.patch("/api/settings/search", json={"source": "podcastindex", "enabled": True})
    assert switch.status_code == 409
    assert switch.json()["reason"] == "api_key_missing"
    assert real_sources(client)["podcastindex"]["enabled"] is False
    off = client.patch("/api/settings/search", json={"source": "podcastindex", "enabled": False})
    assert off.status_code == 200


def test_with_the_key_in_the_environment_the_source_is_available_and_on(tmp_path):
    from tests.helpers.app import make_client

    with make_client(tmp_path, PODCASTINDEX_API_KEY=KEY, PODCASTINDEX_API_SECRET=SECRET) as running:
        view = real_sources(running)["podcastindex"]
        assert view["enabled"] is True
        assert "available" not in view
        assert "unavailable_reason" not in view


@pytest.mark.parametrize(
    "env",
    [
        {"PODCASTINDEX_API_KEY": KEY},
        {"PODCASTINDEX_API_SECRET": SECRET},
        {"PODCASTINDEX_API_KEY": KEY, "PODCASTINDEX_API_SECRET": "has a space"},
        {"PODCASTINDEX_API_KEY": "tab\there", "PODCASTINDEX_API_SECRET": SECRET},
    ],
)
def test_half_a_pair_or_an_unusable_value_is_a_missing_key_and_the_app_starts(
    tmp_path, env, capsys
):
    from tests.helpers.app import make_client

    with make_client(tmp_path, **env) as running:
        assert real_sources(running)["podcastindex"]["unavailable_reason"] == "api_key_missing"
    out = capsys.readouterr().out  # the app's JSON log lines
    assert "Podcast Index credentials are not usable" in out
    for secret in (KEY, SECRET, "has a space", "tab\there"):
        assert secret not in out


def test_an_episode_list_of_an_unavailable_source_is_a_409_with_the_reason(client):
    """The hit is not in the index of a source that is not asked; the answer is the reason."""
    answer = episodes(client, item_id=SHOW)
    assert answer.status_code == 409
    assert answer.json()["reason"] == "api_key_missing"


# --- the artwork: any host, but nothing else ----------------------------------------------------------------


class RecordingFetcher:
    def __init__(self, body: bytes = png(8, 8), error: Exception | None = None):
        self.body = body
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def fetch_bytes(self, url, **options):
        self.calls.append((url, options))
        if self.error is not None:
            raise self.error
        return Fetched(url, "image/png", self.body, len(self.body))


def pictures(tmp_path, *hits, fetcher=None):
    adapter = podcasts_adapter()
    adapter.results = list(hits)
    search_service = SearchService(fake_registry(adapter), None, lambda: None, context())
    thumbs = ThumbService(
        search_service,
        ThumbCache(tmp_path / "thumbs"),
        default_fetcher=fetcher or RecordingFetcher(),
    )
    import asyncio

    asyncio.run(search_service.search("anything", 1))
    return thumbs, adapter


def test_the_artwork_of_a_show_is_fetched_from_its_own_host_with_no_credentials(tmp_path):
    fetcher = RecordingFetcher()
    hit = podcast_hit("7001", "Show", PODCAST_FEED)
    hit = SearchResult(
        **{**hit.__dict__, "thumbnail_url": "https://cdn.some-show.example/art.jpg?v=3"}
    )
    thumbs, _ = pictures(tmp_path, hit, fetcher=fetcher)
    assert thumbs.get("podcastindex", "7001").content_type == "image/png"
    ((url, options),) = fetcher.calls
    assert url == "https://cdn.some-show.example/art.jpg?v=3"
    assert options["require_https"] is True
    assert options["max_bytes"] == 512 * 1024
    assert options["max_redirects"] == 3
    assert options["allow_host"]("cdn.some-show.example")
    assert "extra_headers" not in options
    assert "extra_headers_host" not in options


def test_an_artwork_address_that_is_not_https_is_not_a_thumbnail(tmp_path):
    adapter = podcasts_adapter()
    adapter.results = [
        SearchResult(
            **{
                **podcast_hit("7001", "A", PODCAST_FEED).__dict__,
                "thumbnail_url": "http://cdn.example/a.jpg",
            }
        ),
        SearchResult(
            **{
                **podcast_hit("7002", "B", PODCAST_FEED).__dict__,
                "thumbnail_url": "https://u:p@cdn.example/a.jpg",
            }
        ),
        SearchResult(
            **{
                **podcast_hit("7003", "C", PODCAST_FEED).__dict__,
                "thumbnail_url": "ftp://cdn.example/a.jpg",
            }
        ),
    ]
    service = SearchService(fake_registry(adapter), None, lambda: None, context())
    import asyncio

    outcome = asyncio.run(service.search("anything", 1))
    assert [hit.get("thumb") for hit in outcome.results] == [None, None, None]


def test_artwork_that_is_no_picture_or_fails_is_a_miss_and_is_never_stored(tmp_path):
    for fetcher in (
        RecordingFetcher(b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
        RecordingFetcher(error=FetchError("blocked", "refused")),
        RecordingFetcher(error=FetchError("bad_response", "more than 3 redirects")),
    ):
        thumbs, _ = pictures(tmp_path, podcast_hit("7001", "Show", PODCAST_FEED), fetcher=fetcher)
        with pytest.raises(ThumbMiss):
            thumbs.get("podcastindex", "7001")
    assert not list((tmp_path / "thumbs").glob("*")) if (tmp_path / "thumbs").exists() else True


@pytest.mark.security
def test_the_real_fetcher_sends_the_api_headers_to_the_api_and_none_to_an_artwork_host(tmp_path):
    """One SafeFetcher, one local server: the search call carries the three headers, the artwork
    fetch from another host carries none, and a redirect from the API to an artwork host drops them."""
    server = Server()
    try:
        world = World(server)
        world.names["api.podcastindex.org"] = [PUBLIC]
        world.names["cdn.some-show.example"] = [PUBLIC]
        fetcher: SafeFetcher = world.fetcher()
        server.routes[request_path(pi.search_url("show", 10))] = (
            200,
            {"Content-Type": "application/json"},
            json.dumps(
                {
                    "feeds": [
                        {
                            "id": 7001,
                            "title": "Show",
                            "url": PODCAST_FEED,
                            "artwork": "https://cdn.some-show.example/art.png",
                        }
                    ]
                }
            ).encode(),
        )
        server.routes["/art.png"] = (200, {"Content-Type": "image/png"}, png(8, 8))
        settings = type(
            "S",
            (),
            {
                "podcastindex_api_key": KEY,
                "podcastindex_api_secret": SECRET,
                "podcastindex_configured": True,
            },
        )()
        adapter = pi.PodcastIndexAdapter(
            type("C", (), {"settings": settings, "fetcher": fetcher})(),
            clock=lambda: 1_763_100_000.0,
        )
        hits = adapter.search("show", 10, time.monotonic() + 5)
        assert [h.item_id for h in hits] == ["7001"]
        api_request = server.request_headers[-1]
        assert api_request["X-Auth-Key"] == KEY
        assert (
            api_request["Authorization"]
            == pi.auth_headers(KEY, SECRET, 1_763_100_000.0)["Authorization"]
        )
        search_service = SearchService(
            fake_registry(_Wrap(pi.SPEC, hits)), None, lambda: None, context()
        )
        import asyncio

        asyncio.run(search_service.search("show", 1))
        thumbs = ThumbService(search_service, ThumbCache(tmp_path / "t"), default_fetcher=fetcher)
        assert thumbs.get("podcastindex", "7001").content_type == "image/png"
        art_request = server.request_headers[-1]
        assert server.seen[-1] == "cdn.some-show.example /art.png"
        for name in ("X-Auth-Key", "X-Auth-Date", "Authorization", "Cookie"):
            assert name not in art_request
    finally:
        server.close()


def request_path(url: str) -> str:
    """The path and query the test server sees for a URL."""
    parts = urlsplit(url)
    return f"{parts.path}?{parts.query}"


class _Wrap(FakeAdapter):
    """A source that answers with hits the real adapter parsed (for the end-to-end test)."""

    def __init__(self, spec, hits):
        super().__init__(spec, results=list(hits))


@pytest.mark.security
def test_an_api_redirect_to_another_host_drops_the_credentials(tmp_path):
    server = Server()
    try:
        world = World(server)
        world.names["api.podcastindex.org"] = [PUBLIC]
        world.names["cdn.some-show.example"] = [PUBLIC]
        server.routes[request_path(pi.search_url("x", 10))] = (
            302,
            {"Location": "https://cdn.some-show.example/elsewhere"},
            b"",
        )
        server.routes["/elsewhere"] = (200, {"Content-Type": "application/json"}, b'{"feeds": []}')
        settings = type("S", (), {"podcastindex_api_key": KEY, "podcastindex_api_secret": SECRET})()
        adapter = pi.PodcastIndexAdapter(
            type("C", (), {"settings": settings, "fetcher": world.fetcher()})(), clock=lambda: 1.0
        )
        adapter.search("x", 10, time.monotonic() + 5)
        assert "X-Auth-Key" in server.request_headers[0]
        assert "X-Auth-Key" not in server.request_headers[1]
        assert "Authorization" not in server.request_headers[1]
    finally:
        server.close()


def test_the_account_list_helper_matches_the_follow_tables(tmp_path):
    with auth_running(tmp_path) as base:
        db = base.app.state.db
        feeds, channels = accounts.followed_refs(db, 1)
        assert feeds == set()
        assert channels == {}
