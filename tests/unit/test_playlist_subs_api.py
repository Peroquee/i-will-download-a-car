"""The playlist subscription routes (issue #156, part 4): who may use them, subscribing (the
baseline, the options and their rights, the whole playlist at once), the list, the tiles of a
subscription, leaving, "check now" and the paced run of "Load whole playlist". Fake listings;
nothing touches the network."""

from __future__ import annotations

import pytest

from tests.helpers.accounts_app import client_for, db_of, running
from tests.helpers.accounts_app import people as make_people
from tests.helpers.app import stop_download_workers
from tests.helpers.fake_search import context, fake_registry
from tests.unit.test_channel_tiles import youtube_adapter
from tests.unit.test_playlists_api import PLAYLIST, FakeLister, Woken, vid
from ytp import accounts, backcatalog, jobs, playlist_subs
from ytp.channel_tiles import ChannelTiles, PlaylistTileLister
from ytp.playlist_poller import PlaylistPoller
from ytp.playlist_runs import PlaylistRuns
from ytp.search.service import SearchService
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE

pytestmark = [pytest.mark.real_auth]

BASE = "/api/playlist-subscriptions"


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)
    with running(tmp_path) as client:
        app = client.app
        db = db_of(client)
        fake = FakeLister(total=5)
        app.state.search = SearchService(
            fake_registry(youtube_adapter()), app.state.settings, lambda: app.state.db, context()
        )
        app.state.playlist_tiles = ChannelTiles(PlaylistTileLister(fake))
        app.state.playlist_runs = PlaylistRuns(db, fake)
        app.state.youtube_worker = Woken()
        app.state.playlist_poller = PlaylistPoller(
            db, app.state.playlist_runs, app.state.youtube_worker, poll_minutes=60
        )
        client.lister = fake
        yield client


@pytest.fixture
def people(app_client):
    return make_people(app_client)


def subscribe(who, **extra):
    return who.post(BASE, json={"playlist": PLAYLIST, **extra})


ROUTES = [
    ("POST", BASE, {"playlist": PLAYLIST}),
    ("GET", BASE, None),
    ("GET", f"{BASE}/1/videos", None),
    ("DELETE", f"{BASE}/1", None),
    ("POST", f"{BASE}/1/poll", None),
    ("POST", f"{BASE}/1/backcatalog/preview", None),
    ("POST", f"{BASE}/1/backcatalog", None),
    ("POST", f"{BASE}/1/backcatalog/pause", None),
    ("POST", f"{BASE}/1/backcatalog/continue", None),
    ("POST", f"{BASE}/1/backcatalog/cancel", None),
]


@pytest.mark.parametrize(("method", "path", "payload"), ROUTES)
def test_every_route_needs_a_login(app_client, method, path, payload):
    reply = client_for(app_client, None).request(method, path, json=payload)
    assert reply.status_code == 401


# --- subscribing -----------------------------------------------------------------------------


def test_subscribing_makes_a_subscription_with_the_playlist_as_it_is_now(app_client, people):
    reply = subscribe(people.alice, target="music")
    assert reply.status_code == 201, reply.text
    body = reply.json()
    sub = body["subscription"]
    assert body["created"] is True
    assert body["run"] is None
    assert (sub["kind"], sub["title"], sub["target"], sub["audio_only"]) == (
        "playlist", "Mix of 2026", "music", True,
    )  # fmt: skip
    assert sub["counts"] == {"known": 5, "queued": 0, "skipped": 0, "absent": 0}
    assert (sub["follower_count"], sub["following"], sub["followers"]) == (1, True, None)
    assert sub["playlist_url"] == f"https://www.youtube.com/playlist?list={PLAYLIST}"
    assert sub["backcatalog"] is None
    assert jobs.list_jobs(db_of(app_client)) == [], "nothing that was there is loaded"


def test_a_second_account_follows_the_same_subscription(app_client, people):
    first = subscribe(people.alice, target="music").json()["subscription"]
    again = subscribe(people.bob, target="video")
    assert again.status_code == 200
    body = again.json()
    assert body["created"] is False
    assert body["subscription"]["id"] == first["id"]
    assert body["subscription"]["target"] == "music", "the first subscriber's settings"
    assert body["subscription"]["follower_count"] == 2
    assert body["subscription"]["followers"] is None, "the names are the admin's to see"
    listed = people.admin.get(BASE).json()["playlist_subscriptions"][0]
    assert (listed["followers"], listed["following"]) == (["alice", "bob"], False)


def test_what_is_refused_has_its_own_kind_and_nothing_is_listed(app_client, people):
    for link, kind in (("RDdQw4w9WgXcQ", "mix"), ("WL", "personal")):
        reply = people.alice.post(BASE, json={"playlist": link})
        assert (reply.status_code, reply.json()["kind"]) == (422, kind)
    assert people.alice.post(BASE, json={"playlist": "nonsense"}).status_code == 404
    assert app_client.lister.list_calls == []


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"playlist": 5},
        {"playlist": PLAYLIST, "target": "podcast"},
        {"playlist": PLAYLIST, "whole": "yes"},
        {"playlist": PLAYLIST, "title": "My name"},  # the page names nothing but the id
    ],
)
def test_a_body_that_is_not_the_dialogs_is_a_422(app_client, people, payload):
    assert people.alice.post(BASE, json=payload).status_code == 422
    assert playlist_subs.list_all(db_of(app_client)) == []


@pytest.mark.parametrize(
    ("kind", "status"), [("private", 404), ("bot_check", 502), ("network", 502), ("timeout", 504)]
)
def test_a_listing_that_fails_makes_no_subscription(app_client, people, kind, status):
    app_client.lister.error = ProbeError(kind, f"message {kind}")
    reply = subscribe(people.alice)
    assert (reply.status_code, reply.json()["kind"]) == (status, kind)
    assert playlist_subs.list_all(db_of(app_client)) == []


def test_the_options_follow_the_rules_of_a_single_download(app_client, people):
    assert subscribe(people.alice, max_height=123).status_code == 400
    assert subscribe(people.alice, sponsorblock="always").status_code == 400
    accounts.set_resolution_settings(db_of(app_client), people.alice_id, can_set_resolution=False)
    assert subscribe(people.alice, max_height=2160).status_code == 403
    assert subscribe(people.alice, sponsorblock="remove").status_code == 403
    assert playlist_subs.list_all(db_of(app_client)) == []
    ok = subscribe(people.bob, max_height=720, sponsorblock="off")
    assert ok.status_code == 201
    row = playlist_subs.list_all(db_of(app_client))[0]
    assert (row.max_height, row.sponsorblock) == (720, "off")


def test_there_is_a_limit(app_client, people, monkeypatch):
    monkeypatch.setattr(playlist_subs, "MAX_PLAYLIST_SUBSCRIPTIONS", 0)
    reply = subscribe(people.alice)
    assert (reply.status_code, reply.json()["kind"]) == (409, "too_many")


def test_the_whole_playlist_can_start_with_the_subscription(app_client, people):
    reply = subscribe(people.alice, target="music", whole=True)
    assert reply.status_code == 201, reply.text
    run = reply.json()["run"]
    assert (run["status"], run["total"]) == ("running", 5)
    assert app_client.app.state.youtube_worker.count >= 1
    shown = people.alice.get(BASE).json()["playlist_subscriptions"][0]
    assert shown["backcatalog"]["total"] == 5


# --- the list --------------------------------------------------------------------------------


def test_everybody_sees_what_they_follow_and_an_admin_sees_all(app_client, people):
    subscribe(people.alice)
    mine = people.alice.get(BASE).json()["playlist_subscriptions"]
    assert [s["title"] for s in mine] == ["Mix of 2026"]
    assert people.bob.get(BASE).json()["playlist_subscriptions"] == []
    assert len(people.admin.get(BASE).json()["playlist_subscriptions"]) == 1


# --- a subscription's popup, leaving, check now ----------------------------------------------


def test_the_tiles_of_a_subscription_are_the_playlists_for_a_follower_only(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    tiles = people.alice.get(f"{BASE}/{sub['id']}/videos").json()
    assert [t["item_id"] for t in tiles["tiles"]] == [vid(n) for n in range(1, 6)]
    assert tiles["subscription_id"] == sub["id"]
    assert people.bob.get(f"{BASE}/{sub['id']}/videos").status_code == 404
    assert people.admin.get(f"{BASE}/{sub['id']}/videos").status_code == 200


def test_the_probe_and_the_tiles_say_which_subscription_is_the_askers(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    link = f"https://youtu.be/dQw4w9WgXcQ?list={PLAYLIST}"
    probe = people.alice.post("/api/playlists/probe", json={"link": link})
    assert probe.json()["subscription_id"] == sub["id"]
    page = people.alice.get(f"/api/playlists/{PLAYLIST}/videos").json()
    assert page["subscription_id"] == sub["id"]
    assert people.bob.get(f"/api/playlists/{PLAYLIST}/videos").json()["subscription_id"] is None


def test_leaving_ends_a_subscription_with_its_last_follower(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    subscribe(people.bob)
    assert people.alice.delete(f"{BASE}/{sub['id']}").status_code == 204
    assert people.alice.delete(f"{BASE}/{sub['id']}").status_code == 404
    assert len(playlist_subs.list_all(db_of(app_client))) == 1
    assert people.bob.delete(f"{BASE}/{sub['id']}").status_code == 204
    assert playlist_subs.list_all(db_of(app_client)) == []


def test_an_admin_can_end_it_for_everybody_and_nobody_else(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    subscribe(people.bob)
    assert people.alice.delete(f"{BASE}/{sub['id']}?everyone=1").status_code == 204
    assert len(playlist_subs.list_all(db_of(app_client))) == 1, "only her own follow went"
    assert people.admin.delete(f"{BASE}/{sub['id']}?everyone=1").status_code == 204
    assert playlist_subs.list_all(db_of(app_client)) == []


def test_check_now_queues_what_is_new_and_says_so(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    app_client.lister.total = 7
    reply = people.alice.post(f"{BASE}/{sub['id']}/poll")
    assert (reply.status_code, reply.json()) == (200, {"queued": 2})
    db = db_of(app_client)
    assert {j.external_id for j in jobs.list_jobs(db)} == {vid(6), vid(7)}
    assert people.bob.post(f"{BASE}/{sub['id']}/poll").status_code == 404
    shown = people.alice.get(BASE).json()["playlist_subscriptions"][0]
    assert shown["last_checked"] is not None
    assert shown["counts"]["queued"] == 2


def test_check_now_reports_a_bot_check_and_records_it(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    app_client.lister.error = ProbeError("bot_check", "YouTube asks for a check")
    reply = people.alice.post(f"{BASE}/{sub['id']}/poll")
    assert (reply.status_code, reply.json()["kind"]) == (502, "bot_check")
    assert people.alice.get(BASE).json()["playlist_subscriptions"][0]["last_error"] == (
        "YouTube asks for a check"
    )


# --- the whole playlist ----------------------------------------------------------------------


def test_the_preview_answers_what_a_run_would_take_for_the_options(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    reply = people.alice.post(f"{BASE}/{sub['id']}/backcatalog/preview")
    assert reply.status_code == 200, reply.text
    data = reply.json()
    assert (data["count"], data["listed"], data["run"]) == (5, 5, None)
    assert data["rate_limit"] == app_client.app.state.settings.backcatalog_rate_limit
    assert jobs.list_jobs(db_of(app_client)) == [], "a preview stores nothing"


def test_the_run_belongs_to_the_followers_and_is_controlled_like_a_channels(app_client, people):
    sub = subscribe(people.alice, target="music").json()["subscription"]
    subscribe(people.bob)
    path = f"{BASE}/{sub['id']}/backcatalog"
    started = people.alice.post(path)
    assert started.status_code == 201, started.text
    assert started.json()["run"]["total"] == 5
    again = people.bob.post(path)
    assert (again.status_code, again.json()["kind"]) == (409, "active")
    paused = people.bob.post(f"{path}/pause")
    assert paused.json()["run"]["status"] == "paused"
    assert people.alice.post(f"{path}/continue").json()["run"]["status"] == "running"
    assert people.alice.post(f"{path}/cancel").json()["run"]["status"] == "cancelled"
    assert people.alice.post(f"{path}/cancel").status_code == 409
    run = backcatalog.get_playlist_run(db_of(app_client), sub["id"])
    assert run.status == "cancelled"


def test_the_jobs_of_a_subscribed_playlists_run_are_visible_to_every_follower(app_client, people):
    sub = subscribe(people.alice, target="music").json()["subscription"]
    subscribe(people.bob)
    people.alice.post(f"{BASE}/{sub['id']}/backcatalog")
    manager = backcatalog.BackcatalogManager(
        db_of(app_client), None, None, playlists=app_client.app.state.playlist_runs
    )
    assert manager.tick() == backcatalog.WAITING_MAX
    for who in (people.alice_id, people.bob_id):
        mine = jobs.queue_order(db_of(app_client), who)
        assert len(mine) == backcatalog.WAITING_MAX
        assert all(j.type == JOB_TYPE for j in mine)


def test_a_run_of_somebody_elses_subscription_is_not_there(app_client, people):
    sub = subscribe(people.alice).json()["subscription"]
    for action in ("backcatalog", "backcatalog/preview", "backcatalog/pause"):
        assert people.bob.post(f"{BASE}/{sub['id']}/{action}").status_code == 404
