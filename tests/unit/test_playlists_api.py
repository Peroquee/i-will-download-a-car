"""The playlist routes (issue #156): who may use them, the input probe and its refusals (mix,
personal list, private, bot check), the paged listing and what a tile carries, the id that is
checked on every path, the paced run (preview, start, the options' rights, one per playlist) and
its controls. Fake listings; nothing touches the network."""

from __future__ import annotations

import pytest

from tests.helpers.accounts_app import db_of, running
from tests.helpers.accounts_app import people as make_people
from tests.helpers.app import stop_download_workers
from tests.helpers.fake_search import context, fake_registry
from tests.unit.test_channel_tiles import youtube_adapter
from ytp import accounts, backcatalog, jobs, playlist_store
from ytp.channel_tiles import PAGE_SIZE, ChannelTiles, PlaylistTileLister
from ytp.channel_videos import PlaylistEntry, PlaylistListing, TileEntry, TileListing
from ytp.playlist_runs import PACED_FROM, PlaylistRuns
from ytp.search.service import SearchService
from ytp.video_filter import VideoTraits
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE

pytestmark = [pytest.mark.real_auth]

PLAYLIST = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
OTHER = "PLbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
LINK = f"https://www.youtube.com/playlist?list={PLAYLIST}"


def vid(n: int) -> str:
    return f"vid{n:08d}"


class FakeLister:
    """Both faces of a ChannelLister that the playlist code uses."""

    def __init__(self, total=60):
        self.total = total
        self.error: ProbeError | None = None
        self.tile_calls: list[tuple[str, int]] = []
        self.list_calls: list[tuple[str, int]] = []

    def list_playlist_tiles(self, playlist_id, limit):
        self.tile_calls.append((playlist_id, limit))
        if self.error is not None:
            raise self.error
        count = min(self.total, limit)
        tiles = [
            TileEntry(vid(n), f"Track {n}", 200, 10 + n, None, False, f"Artist {n % 2} - Topic")
            for n in range(1, count + 1)
        ]
        return TileListing(tiles, count, self.total <= limit, True, "Mix of 2026", "DJ Owner")

    def list_playlist(self, playlist_id, limit):
        self.list_calls.append((playlist_id, limit))
        if self.error is not None:
            raise self.error
        entries = [
            PlaylistEntry(
                vid(n),
                f"Track {n}",
                f"Artist {n % 2} - Topic",
                200,
                None,
                None,
                VideoTraits(duration=200),
            )
            for n in range(1, min(self.total, limit) + 1)
        ]
        return PlaylistListing("Mix of 2026", "DJ Owner", entries, len(entries), True)


class Woken:
    def __init__(self):
        self.count = 0

    def wake(self):
        self.count += 1


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)  # the real worker thread must not claim the test's jobs
    with running(tmp_path) as client:
        app = client.app
        db = db_of(client)
        fake = FakeLister()
        app.state.search = SearchService(
            fake_registry(youtube_adapter()), app.state.settings, lambda: app.state.db, context()
        )
        app.state.playlist_tiles = ChannelTiles(PlaylistTileLister(fake))
        app.state.playlist_runs = PlaylistRuns(
            db, fake, rate_limit=app.state.settings.backcatalog_rate_limit
        )
        app.state.youtube_worker = Woken()
        client.lister = fake
        yield client


@pytest.fixture
def people(app_client):
    return make_people(app_client)


def body(**extra):
    return {"videos": "all", **extra}


ROUTES = [
    ("POST", "/api/playlists/probe", {"link": LINK}),
    ("GET", f"/api/playlists/{PLAYLIST}/videos", None),
    ("POST", f"/api/playlists/{PLAYLIST}/run/preview", body()),
    ("POST", f"/api/playlists/{PLAYLIST}/run", body()),
    ("GET", f"/api/playlists/{PLAYLIST}/run", None),
    ("POST", f"/api/playlists/{PLAYLIST}/run/pause", None),
    ("POST", f"/api/playlists/{PLAYLIST}/run/continue", None),
    ("POST", f"/api/playlists/{PLAYLIST}/run/cancel", None),
]


# --- rights ------------------------------------------------------------------------------------


@pytest.mark.parametrize(("method", "path", "payload"), ROUTES)
def test_every_route_needs_a_login(app_client, method, path, payload):
    from tests.helpers.accounts_app import client_for

    nobody = client_for(app_client, None)
    reply = nobody.request(method, path, json=payload)
    assert reply.status_code == 401
    assert app_client.lister.tile_calls == app_client.lister.list_calls == []


def test_any_signed_in_account_may_list_like_it_may_download(app_client, people):
    for who in (people.alice, people.bob, people.admin):
        assert who.post("/api/playlists/probe", json={"link": LINK}).status_code == 200


# --- the probe ---------------------------------------------------------------------------------


def test_the_probe_names_the_playlist_and_the_threshold(app_client, people):
    reply = people.alice.post("/api/playlists/probe", json={"link": LINK})
    assert reply.status_code == 200, reply.text
    assert reply.json() == {
        "playlist_id": PLAYLIST,
        "title": "Mix of 2026",
        "owner": "DJ Owner",
        "subscription_id": None,
        "paced_from": PACED_FROM,
    }
    assert app_client.lister.tile_calls[0][0] == PLAYLIST, "the id is the server's, rebuilt"


def test_a_video_link_with_a_list_is_the_same_playlist(app_client, people):
    link = f"https://www.youtube.com/watch?v=dQw4w9WgXcQ&list={PLAYLIST}&index=4"
    reply = people.alice.post("/api/playlists/probe", json={"link": link})
    assert reply.json()["playlist_id"] == PLAYLIST


@pytest.mark.parametrize(
    ("link", "kind"),
    [
        ("https://www.youtube.com/playlist?list=RDdQw4w9WgXcQ", "mix"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ", "mix"),
        ("https://www.youtube.com/playlist?list=WL", "personal"),
        ("https://www.youtube.com/playlist?list=LL", "personal"),
        ("https://www.youtube.com/playlist?list=FLUCsXVk37bltHxD1rDPwtNM8Q", "personal"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "invalid"),
        ("https://example.com/playlist?list=" + PLAYLIST, "invalid"),
        ("nonsense", "invalid"),
    ],
)
def test_what_is_refused_has_its_own_message_and_never_reaches_youtube(
    app_client, people, link, kind
):
    reply = people.alice.post("/api/playlists/probe", json={"link": link})
    assert reply.status_code == 422
    assert reply.json()["kind"] == kind
    assert reply.json()["detail"]
    assert app_client.lister.tile_calls == []


@pytest.mark.parametrize(
    ("kind", "status"),
    [("private", 404), ("not_found", 404), ("bot_check", 502), ("network", 502), ("timeout", 504)],
)
def test_the_listings_errors_are_reported_as_they_are(app_client, people, kind, status):
    app_client.lister.error = ProbeError(kind, f"message for {kind}")
    reply = people.alice.post("/api/playlists/probe", json={"link": LINK})
    assert reply.status_code == status
    assert reply.json() == {"detail": f"message for {kind}", "kind": kind}


def test_the_probe_takes_a_link_and_nothing_else(app_client, people):
    for payload in ({}, {"link": 5}, {"link": LINK, "playlist_id": OTHER}, {"link": "x" * 3000}):
        assert people.alice.post("/api/playlists/probe", json=payload).status_code == 422


# --- the listing -------------------------------------------------------------------------------


def test_a_page_is_24_tiles_in_the_playlists_order_and_the_next_comes_from_the_cache(
    app_client, people
):
    first = people.alice.get(f"/api/playlists/{PLAYLIST}/videos").json()
    assert [t["item_id"] for t in first["tiles"]] == [vid(n) for n in range(1, 25)]
    assert first["more"] is True
    assert (first["title"], first["owner"]) == ("Mix of 2026", "DJ Owner")
    second = people.alice.get(f"/api/playlists/{PLAYLIST}/videos?offset=24&limit=24").json()
    assert second["tiles"][0]["item_id"] == vid(25)
    assert len(app_client.lister.tile_calls) == 1, "scrolling does not list again"


def test_a_tile_is_a_hit_the_download_dialog_takes_with_the_videos_own_channel(app_client, people):
    tile = people.alice.get(f"/api/playlists/{PLAYLIST}/videos").json()["tiles"][0]
    assert tile["source"] == "youtube"
    assert tile["item_id"] == vid(1)
    assert tile["kind"] == "youtube"
    assert tile["suggested_target"] == "video"
    assert tile["suggested_metadata"] == {
        "title": "Track 1",
        "channel": "Artist 1 - Topic",
        "artist": "Artist 1",
        "album": "Singles",  # what a music track of a playlist starts with, never the list's name
        "audio_only": True,
    }
    assert tile["thumb"] is True
    assert tile["views"] == 11
    assert tile["page_url"] == f"https://www.youtube.com/watch?v={vid(1)}"
    assert "thumbnail_url" not in tile, "the page never sees an address"
    assert "channel_id" not in tile


def test_what_is_already_downloaded_or_queued_is_marked(app_client, people):
    done, _ = jobs.submit_job(db_of(app_client), JOB_TYPE, vid(1), "{}", retry_failed=False)
    jobs.transition(db_of(app_client), done.id, "done", expected=("queued",))
    jobs.submit_job(db_of(app_client), JOB_TYPE, vid(2), "{}", retry_failed=False)
    tiles = people.alice.get(f"/api/playlists/{PLAYLIST}/videos").json()["tiles"]
    assert (tiles[0]["state"], tiles[0]["can_redownload"]) == ("done", True)
    assert (tiles[1]["state"], tiles[1]["can_redownload"]) == ("active", False)
    assert "state" not in tiles[2]


def test_the_id_of_the_path_is_checked_before_anything_is_asked(app_client, people):
    for bad, status in (("RDdQw4w9WgXcQ", 422), ("WL", 422), ("nonsense", 404), ("PL..", 404)):
        reply = people.alice.get(f"/api/playlists/{bad}/videos")
        assert reply.status_code == status, bad
    assert app_client.lister.tile_calls == []


def test_a_page_past_the_end_is_empty_and_the_numbers_are_clamped(app_client, people):
    app_client.lister.total = 30
    last = people.alice.get(f"/api/playlists/{PLAYLIST}/videos?offset=24").json()
    assert len(last["tiles"]) == 6
    assert last["more"] is False
    huge = people.alice.get(f"/api/playlists/{PLAYLIST}/videos?offset=-5&limit=9999").json()
    assert len(huge["tiles"]) == 30
    assert PAGE_SIZE * 2 == 48


def test_a_bot_check_while_paging_is_the_error_answer(app_client, people):
    app_client.lister.error = ProbeError("bot_check", "YouTube asks for a check")
    reply = people.alice.get(f"/api/playlists/{PLAYLIST}/videos")
    assert (reply.status_code, reply.json()["kind"]) == (502, "bot_check")


# --- the run: preview and start -----------------------------------------------------------


def test_the_preview_answers_what_the_run_would_take(app_client, people):
    reply = people.alice.post(f"/api/playlists/{PLAYLIST}/run/preview", json=body())
    assert reply.status_code == 200, reply.text
    data = reply.json()
    assert (data["count"], data["listed"], data["known"]) == (60, 60, 0)
    assert data["skipped"] == {"live": 0, "premiere": 0, "short": 0}
    assert data["paced_from"] == PACED_FROM
    assert data["estimate_bytes"] > 0
    assert data["rate_limit"] == app_client.app.state.settings.backcatalog_rate_limit
    assert playlist_store.find(db_of(app_client), PLAYLIST) is None, "a preview stores nothing"


def test_start_makes_one_run_for_the_starter_and_wakes_the_worker(app_client, people):
    reply = people.alice.post(
        f"/api/playlists/{PLAYLIST}/run", json=body(target="music", audio_only=True)
    )
    assert reply.status_code == 201, reply.text
    run = reply.json()["run"]
    assert (run["status"], run["total"], run["done"]) == ("running", 60, 0)
    assert app_client.app.state.youtube_worker.count == 1
    state = people.alice.get(f"/api/playlists/{PLAYLIST}/run")
    assert state.status_code == 200
    assert state.json()["run"]["total"] == 60


def test_a_playlist_with_a_running_run_cannot_be_started_again(app_client, people):
    assert people.alice.post(f"/api/playlists/{PLAYLIST}/run", json=body()).status_code == 201
    again = people.alice.post(f"/api/playlists/{PLAYLIST}/run", json=body())
    assert (again.status_code, again.json()["kind"]) == (409, "active")
    other = people.bob.post(f"/api/playlists/{PLAYLIST}/run", json=body())
    assert (other.status_code, other.json()["kind"]) == (409, "active")


def test_nothing_to_download_is_a_409_with_its_own_kind(app_client, people):
    app_client.lister.total = 2
    for n in (1, 2):
        jobs.submit_job(db_of(app_client), JOB_TYPE, vid(n), "{}", retry_failed=False)
    reply = people.alice.post(f"/api/playlists/{PLAYLIST}/run", json=body())
    assert (reply.status_code, reply.json()["kind"]) == (409, "nothing")


def test_a_selection_of_ids_takes_only_those(app_client, people):
    reply = people.alice.post(
        f"/api/playlists/{PLAYLIST}/run/preview", json={"videos": [vid(3), vid(1)]}
    )
    assert reply.json()["count"] == 2


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"videos": []},
        {"videos": "some"},
        {"videos": ["short"]},
        {"videos": ["../../../x1"]},
        {"videos": "all", "playlist_id": OTHER},
        {"videos": "all", "target": "podcast"},
        {"videos": "all", "audio_only": True},  # audio only is for music
        {"videos": "all", "album": "Road trip"},  # an album is for music
        {"videos": "all", "channel": "a/b"},
        {"videos": "all", "channel": ""},
        {"videos": "all", "target": "music", "album": "x" * 300},
        {"videos": "all", "audio_only": "yes"},
    ],
)
def test_a_body_that_is_not_the_dialogs_is_refused_before_anything_is_listed(
    app_client, people, payload
):
    for path in ("run", "run/preview"):
        reply = people.alice.post(f"/api/playlists/{PLAYLIST}/{path}", json=payload)
        assert reply.status_code == 422, path
    assert app_client.lister.list_calls == []


def test_the_options_follow_the_rules_of_a_single_download(app_client, people):
    path = f"/api/playlists/{PLAYLIST}/run/preview"
    assert people.alice.post(path, json=body(max_height=123)).status_code == 400
    assert people.alice.post(path, json=body(sponsorblock="always")).status_code == 400
    accounts.set_resolution_settings(db_of(app_client), people.alice_id, can_set_resolution=False)
    refused = people.alice.post(path, json=body(max_height=2160))
    assert refused.status_code == 403, "no right to choose a resolution: the same 403"
    assert people.alice.post(path, json=body(sponsorblock="remove")).status_code == 403
    assert people.bob.post(path, json=body(max_height=2160)).status_code == 200


def test_the_id_of_a_run_route_is_checked_too(app_client, people):
    for path in ("run", "run/preview"):
        assert people.alice.post(f"/api/playlists/RDabc/{path}", json=body()).status_code == 422
        assert people.alice.post(f"/api/playlists/nonsense/{path}", json=body()).status_code == 404


# --- the run's controls -------------------------------------------------------------------


def test_only_the_starter_and_an_admin_see_and_control_a_run(app_client, people):
    people.alice.post(f"/api/playlists/{PLAYLIST}/run", json=body())
    path = f"/api/playlists/{PLAYLIST}/run"
    assert people.bob.get(path).status_code == 404, "never a 403: it is just not there"
    for action in ("pause", "continue", "cancel"):
        assert people.bob.post(f"{path}/{action}").status_code == 404
    assert people.admin.get(path).status_code == 200
    assert people.alice.get(f"/api/playlists/{OTHER}/run").status_code == 404, "no such run"


def test_pause_continue_and_cancel_follow_the_state_of_the_run(app_client, people):
    path = f"/api/playlists/{PLAYLIST}/run"
    people.alice.post(path, json=body())
    assert people.alice.post(f"{path}/continue").status_code == 409, "not paused"
    paused = people.alice.post(f"{path}/pause")
    assert (paused.status_code, paused.json()["run"]["status"]) == (200, "paused")
    assert paused.json()["run"]["reason"] == "manual"
    assert people.alice.post(f"{path}/pause").status_code == 409
    resumed = people.alice.post(f"{path}/continue")
    assert resumed.json()["run"]["status"] == "running"
    cancelled = people.alice.post(f"{path}/cancel")
    assert cancelled.json()["run"]["status"] == "cancelled"
    assert people.alice.post(f"{path}/cancel").status_code == 409
    row = playlist_store.find(db_of(app_client), PLAYLIST)
    assert backcatalog.get_playlist_run(db_of(app_client), row.id).status == "cancelled"
    # a finished run can be replaced by a new one
    assert people.alice.post(path, json=body()).status_code == 201
