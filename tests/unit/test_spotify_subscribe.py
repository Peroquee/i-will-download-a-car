"""Following a Spotify playlist (issue #162, part 2): the migration that lets one video belong to
several playlists, a known video that still joins its Spotify playlist in Jellyfin, the subscription
and the nightly poll (new tracks, the <50 / >=50 rule, not found, a failed search), the rows of the
subscriptions list. Fake reader and search; nothing touches the network."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime

import pytest

from tests.helpers.accounts_app import client_for, db_of, running
from tests.helpers.accounts_app import people as make_people
from tests.helpers.app import stop_download_workers
from ytp import accounts, backcatalog, jobs, playlist_files, playlist_store, playlist_subs
from ytp import db as dbmod
from ytp.db import Database
from ytp.feeds import FeedError
from ytp.spotify import SpotifyError, SpotifyPlaylist, SpotifyTrack
from ytp.spotify_import import SpotifyImporter
from ytp.spotify_members import add_known
from ytp.spotify_poller import SpotifyPoller
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE

PLAYLIST = "37i9dQZF1DXcBWIGoYBM5M"
KEY = f"spotify:{PLAYLIST}"
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def track(n: int) -> SpotifyTrack:
    return SpotifyTrack(f"{n:022d}", f"Song {n}", (f"Artist {n}",), 200.0)


def video(n: int) -> str:
    return f"vid{n:08d}"


class FakeReader:
    def __init__(self, count=3):
        self.tracks = tuple(track(n) for n in range(count))
        self.error: SpotifyError | None = None

    def playlist(self, playlist_id):
        if self.error is not None:
            raise self.error
        return SpotifyPlaylist(playlist_id, "Road trip", "Some Person", self.tracks, None)

    def album(self, track_id):
        return "An Album"


class FakeSearch:
    """One video per track, except for the tracks in `missing`; `fail` makes YouTube unreachable."""

    def __init__(self):
        self.missing: set[int] = set()
        self.fail = False

    def __call__(self, url, options, limit):
        if self.fail:
            raise ProbeError("network", "down")
        number = int(url.split("Song ")[1].split(" ")[0].split(")")[0])
        if number in self.missing:
            return []
        return [
            {
                "id": video(number),
                "title": f"Artist {number} - Song {number}",
                "channel": f"Artist {number}",
                "duration": 200,
            }
        ]


class FakeWorker:
    def __init__(self):
        self.woken = 0

    def wake(self):
        self.woken += 1


def music_job(db, n, status="done", **extra):
    meta = {
        "type": "youtube",
        "video_id": video(n),
        "channel": f"Artist {n}",
        "title": f"Song {n}",
        "target": "music",
        "audio_only": True,
        "album": "An Album",
        **extra,
    }
    job, _ = jobs.submit_job(db, JOB_TYPE, f"{video(n)}@music", json.dumps(meta))
    if status != "queued":
        with db.transaction() as conn:
            conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job.id))
    return job


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "app.db")
    yield database
    database.close()


# --- the migration -----------------------------------------------------------------------------


def test_the_migration_keeps_every_row_and_lets_a_video_belong_to_two_playlists(tmp_path):
    conn = dbmod.connect(tmp_path / "old.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version < 34])
    conn.execute(
        "INSERT INTO playlists (id, playlist_id, title) VALUES (1, 'PLa', 'A'), (2, 'PLb', 'B')"
    )
    conn.execute(
        "INSERT INTO playlist_files (job_id, playlist_ref, video_id, target, relpath, synced_at) "
        "VALUES (5, 1, 'v1', 'music', 'A/B/one.m4a', '2026-12-01T00:00:00.000Z'), "
        "(6, 1, 'v2', 'video', 'C/two.mp4', NULL)"
    )
    conn.commit()
    dbmod.migrate(conn, migrations)
    rows = conn.execute("SELECT * FROM playlist_files ORDER BY job_id").fetchall()
    assert [(r["job_id"], r["video_id"], r["relpath"], r["position"]) for r in rows] == [
        (5, "v1", "A/B/one.m4a", None),
        (6, "v2", "C/two.mp4", None),
    ]
    assert rows[0]["synced_at"] == "2026-12-01T00:00:00.000Z"
    assert rows[1]["synced_at"] is None
    # the same job and video in a second playlist is a second row now
    conn.execute(
        "INSERT INTO playlist_files (job_id, playlist_ref, video_id, target, relpath) "
        "VALUES (5, 2, 'v1', 'music', 'A/B/one.m4a')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO playlist_files (job_id, playlist_ref, video_id, target, relpath) "
            "VALUES (9, 2, 'v1', 'music', 'x')"
        )
    # what was filed so far is known by video id
    assert playlist_files.filed(_Wrap(conn), "v1", "music") == "A/B/one.m4a"
    index = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'playlist_files_pending'"
    ).fetchone()
    assert index is not None


class _Wrap:
    """The two methods of Database that `playlist_files.filed` uses, over a bare connection."""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=()):
        return self.conn.execute(sql, params).fetchall()


# --- a known video still joins the playlist ----------------------------------------------------


def test_a_known_and_filed_video_joins_the_playlist_at_once(db, tmp_path):
    ref = playlist_store.remember(db, KEY, "Road trip", "Me")
    job = music_job(db, 1)
    playlist_files.note_filed(db, video(1), "music", "Artist 1/An Album/Song 1.m4a", job.id)
    assert add_known(db, tmp_path, ref.id, video(1), 4) == "recorded"
    (file,) = playlist_files.of_playlist(db, ref.id, "music")
    assert (file.relpath, file.position, file.synced_at) == (
        "Artist 1/An Album/Song 1.m4a",
        4,
        None,
    )


def test_a_known_video_of_an_older_job_is_found_by_the_names_it_was_filed_under(db, tmp_path):
    ref = playlist_store.remember(db, KEY, "Road trip", "Me")
    music_job(db, 2)
    folder = tmp_path / "Artist 2" / "An Album"
    folder.mkdir(parents=True)
    (folder / "Song 2.opus").write_bytes(b"x")
    (folder / "Song 20.opus").write_bytes(b"x")
    assert add_known(db, tmp_path, ref.id, video(2), 0) == "recorded"
    (file,) = playlist_files.of_playlist(db, ref.id, "music")
    assert file.relpath == "Artist 2/An Album/Song 2.opus"


def test_a_video_that_is_still_downloading_is_wanted_and_the_filing_adds_it(db, tmp_path):
    ref = playlist_store.remember(db, KEY, "Road trip", "Me")
    music_job(db, 3, status="downloading")
    assert add_known(db, tmp_path, ref.id, video(3), 2) == "waiting"
    assert playlist_files.of_playlist(db, ref.id, "music") == []
    assert playlist_files.take_wants(db, video(3), "music") == [(ref.id, 2)]
    assert playlist_files.take_wants(db, video(3), "music") == []  # taken once


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_a_failed_job_or_a_missing_file_adds_nothing(db, tmp_path, status):
    ref = playlist_store.remember(db, KEY, "Road trip", "Me")
    music_job(db, 4, status=status)
    assert add_known(db, tmp_path, ref.id, video(4), 0) == "unknown"
    assert add_known(db, tmp_path, ref.id, video(99), 0) == "unknown"
    assert playlist_files.of_playlist(db, ref.id, "music") == []


def test_a_video_of_two_playlists_is_synced_per_playlist(db):
    a = playlist_store.remember(db, "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf", "A", "")
    b = playlist_store.remember(db, KEY, "B", "")
    playlist_files.record(db, 1, a.id, "v1", "music", "X/Y/one.m4a")
    playlist_files.record(db, 1, b.id, "v1", "music", "X/Y/one.m4a", 3)
    playlist_files.mark_synced(db, a.id, playlist_files.of_playlist(db, a.id, "music"))
    assert [f.synced_at is not None for f in playlist_files.of_playlist(db, a.id, "music")] == [
        True
    ]
    assert [f.synced_at is not None for f in playlist_files.of_playlist(db, b.id, "music")] == [
        False
    ]


# --- the nightly poll --------------------------------------------------------------------------


class Setup:
    def __init__(self, db, tmp_path, count=3):
        self.db = db
        self.reader = FakeReader(count)
        self.search = FakeSearch()
        self.importer = SpotifyImporter(self.reader, self.search)
        self.worker = FakeWorker()
        self.alice = accounts.create_with_hash(db, "alice", "x", "user")
        self.bob = accounts.create_with_hash(db, "bob", "x", "user")
        self.library = tmp_path / "Musik"
        self.library.mkdir()
        self.sub, _ = playlist_subs.subscribe(
            db,
            self.alice.id,
            KEY,
            "Road trip",
            "Me",
            [t.track_id for t in self.reader.tracks],
            target="music",
        )
        playlist_subs.subscribe(db, self.bob.id, KEY, "Road trip", "Me", [], target="music")
        self.poller = SpotifyPoller(
            db, None, self.worker, self.importer, self.library,
            poll_minutes=1440, now=lambda: NOW, sleep=lambda seconds: None,
        )  # fmt: skip

    def grow(self, to):
        self.reader.tracks = tuple(track(n) for n in range(to))

    def jobs(self):
        return sorted(jobs.list_jobs(self.db), key=lambda j: j.id)


@pytest.fixture
def setup(db, tmp_path):
    return Setup(db, tmp_path)


def test_what_is_in_the_playlist_at_subscribing_is_never_loaded(setup):
    assert setup.poller.poll(setup.sub) == 0
    assert setup.jobs() == []


def test_a_new_track_is_matched_and_queued_as_audio_only_music_for_every_follower(setup):
    setup.grow(5)
    assert setup.poller.poll(setup.sub) == 2
    first, second = setup.jobs()
    assert first.external_id == f"{video(3)}@music"
    meta = first.metadata
    assert (meta["channel"], meta["title"], meta["album"]) == ("Artist 3", "Song 3", "An Album")
    assert (meta["target"], meta["audio_only"], meta["playlist"]) == ("music", True, KEY)
    assert (meta["playlist_position"], second.metadata["playlist_position"]) == (3, 4)
    assert meta["from_subscription"] is True
    owners = setup.db.query("SELECT account_id FROM job_owners WHERE job_id = ?", (first.id,))
    assert sorted(row["account_id"] for row in owners) == [setup.alice.id, setup.bob.id]
    # looked at, never again: the next look finds nothing new
    assert setup.poller.poll(setup.sub) == 0
    assert len(setup.jobs()) == 2
    assert playlist_subs.counts(setup.db, setup.sub.id)["known"] == 5


def test_a_track_without_a_match_is_noted_and_not_looked_for_again(setup):
    setup.grow(4)
    setup.search.missing = {3}
    assert setup.poller.poll(setup.sub) == 0
    assert setup.jobs() == []
    assert playlist_subs.videos(setup.db, setup.sub.id)[track(3).track_id].state == "skipped"
    setup.search.missing = set()
    assert setup.poller.poll(setup.sub) == 0  # not tried again


def test_a_failed_youtube_search_is_tried_again_at_the_next_look(setup):
    setup.grow(4)
    setup.search.fail = True
    assert setup.poller.poll(setup.sub) == 0
    assert track(3).track_id not in playlist_subs.videos(setup.db, setup.sub.id)
    setup.search.fail = False
    assert setup.poller.poll(setup.sub) == 1


def test_a_track_whose_video_is_known_makes_no_job_but_joins_the_playlist(setup):
    job = music_job(setup.db, 3)
    playlist_files.note_filed(setup.db, video(3), "music", "Artist 3/An Album/Song 3.m4a", job.id)
    setup.grow(4)
    assert setup.poller.poll(setup.sub) == 0
    assert len(setup.jobs()) == 1  # only the one that was there
    (file,) = playlist_files.of_playlist(setup.db, setup.sub.id, "music")
    assert (file.video_id, file.position) == (video(3), 3)


def test_below_the_threshold_new_tracks_are_jobs_at_the_threshold_a_paced_run(db, tmp_path):
    for count, paced in ((49, False), (50, True)):
        sub_db = Database.open(tmp_path / f"{count}.db")
        (tmp_path / str(count)).mkdir()
        world = Setup(sub_db, tmp_path / str(count), count=0)
        world.grow(count)
        queued = world.poller.poll(world.sub)
        run = backcatalog.get_playlist_run(sub_db, world.sub.id)
        assert queued == count
        assert (run is not None) is paced
        assert len(world.jobs()) == (0 if paced else 49)
        if paced:
            assert run.total == 50
            assert run.started_by is None
        sub_db.close()


def test_a_run_that_is_still_going_leaves_the_tracks_for_the_next_look(db, tmp_path):
    world = Setup(db, tmp_path, count=0)
    world.grow(50)
    assert world.poller.poll(world.sub) == 50
    world.grow(100 - 1)  # 49 more
    # the run of the first 50 is still running: 49 < 50 go as jobs, fine; make it 50 again
    world.grow(100)
    assert world.poller.poll(world.sub) == 0  # a second run is refused: the tracks stay new
    assert len(playlist_subs.videos(db, world.sub.id)) == 50


def test_a_spotify_error_is_recorded_and_raised_as_a_feed_error(setup):
    setup.reader.error = SpotifyError(
        "changed", "Spotify changed its page, the playlist could not be read."
    )
    with pytest.raises(FeedError) as caught:
        setup.poller.poll(setup.sub)
    assert caught.value.kind == "bad_feed"
    current = playlist_subs.get(setup.db, setup.sub.id)
    assert "changed its page" in current.last_error
    assert current.poll_errors == 1


def test_a_playlist_that_reached_the_embed_limit_says_so(db, tmp_path):
    world = Setup(db, tmp_path, count=0)
    world.grow(100)
    world.poller.poll(world.sub)
    assert "first 100" in playlist_subs.get(db, world.sub.id).last_error


def test_the_youtube_poller_leaves_spotify_subscriptions_alone(setup):
    from ytp.playlist_poller import PlaylistPoller

    youtube = PlaylistPoller(setup.db, None, setup.worker, poll_minutes=60)
    assert youtube._all() == []
    assert [s.id for s in setup.poller._all()] == [setup.sub.id]


# --- the API: following and the subscriptions list ---------------------------------------------


class Woken:
    def __init__(self):
        self.count = 0
        self.progress: dict = {}

    def wake(self):
        self.count += 1


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)
    with running(tmp_path) as client:
        client.reader = FakeReader(3)
        client.app.state.spotify = SpotifyImporter(client.reader, FakeSearch())
        client.app.state.spotify_poller.importer = client.app.state.spotify
        client.app.state.youtube_worker = Woken()
        yield client


@pytest.fixture
def people(app_client):
    return make_people(app_client)


pytestmark_real_auth = pytest.mark.real_auth


def read(who):
    assert (
        who.post(
            "/api/spotify/playlist", json={"link": f"https://open.spotify.com/playlist/{PLAYLIST}"}
        ).status_code
        == 200
    )


@pytest.mark.real_auth
def test_following_makes_a_music_subscription_with_the_current_tracks_as_baseline(
    app_client, people
):
    read(people.alice)
    reply = people.alice.post("/api/spotify/subscribe", json={"playlist": PLAYLIST})
    assert reply.status_code == 201, reply.text
    sub = playlist_subs.list_all(db_of(app_client))[0]
    assert (sub.playlist_id, sub.target, sub.title) == (KEY, "music", "Road trip")
    assert len(playlist_subs.videos(db_of(app_client), sub.id)) == 3
    joined = people.bob.post("/api/spotify/subscribe", json={"playlist": PLAYLIST})
    assert (joined.status_code, joined.json()["created"]) == (200, False)
    assert len(playlist_subs.list_all(db_of(app_client))) == 1  # one subscription, two followers


@pytest.mark.real_auth
def test_a_playlist_at_the_embed_limit_cannot_be_followed(app_client, people):
    app_client.reader.tracks = tuple(track(n) for n in range(100))
    read(people.alice)
    reply = people.alice.post("/api/spotify/subscribe", json={"playlist": PLAYLIST})
    assert reply.status_code == 409
    assert reply.json()["kind"] == "too_big"
    assert playlist_subs.list_all(db_of(app_client)) == []


@pytest.mark.real_auth
def test_following_needs_a_login_and_a_read_playlist(app_client, people):
    assert (
        client_for(app_client, None)
        .post("/api/spotify/subscribe", json={"playlist": PLAYLIST})
        .status_code
        == 401
    )
    reply = people.alice.post("/api/spotify/subscribe", json={"playlist": PLAYLIST})
    assert (reply.status_code, reply.json()["kind"]) == (409, "expired")


@pytest.mark.real_auth
def test_the_list_marks_a_spotify_subscription_and_its_youtube_only_routes_refuse(
    app_client, people
):
    read(people.alice)
    people.alice.post("/api/spotify/subscribe", json={"playlist": PLAYLIST})
    (view,) = people.alice.get("/api/playlist-subscriptions").json()["playlist_subscriptions"]
    assert view["source"] == "spotify"
    assert view["playlist_url"] == f"https://open.spotify.com/playlist/{PLAYLIST}"
    assert view["target"] == "music"
    base = f"/api/playlist-subscriptions/{view['id']}"
    assert people.alice.get(base + "/videos").status_code == 409
    assert people.alice.post(base + "/backcatalog/preview").status_code == 409
    assert people.alice.post(base + "/backcatalog").status_code == 409
    assert people.alice.delete(base).status_code == 204  # unfollowing works as for any playlist
    assert playlist_subs.list_all(db_of(app_client)) == []


@pytest.mark.real_auth
def test_check_now_runs_the_spotify_poll(app_client, people):
    read(people.alice)
    people.alice.post("/api/spotify/subscribe", json={"playlist": PLAYLIST})
    app_client.reader.tracks = tuple(track(n) for n in range(4))
    (view,) = people.alice.get("/api/playlist-subscriptions").json()["playlist_subscriptions"]
    reply = people.alice.post(f"/api/playlist-subscriptions/{view['id']}/poll")
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"queued": 1}
    assert len(jobs.list_jobs(db_of(app_client))) == 1


@pytest.mark.real_auth
def test_a_youtube_subscription_route_does_not_take_a_spotify_key(app_client, people):
    reply = people.alice.post(
        "/api/playlist-subscriptions", json={"playlist": KEY, "target": "music"}
    )
    assert reply.status_code == 404
    assert (
        people.alice.post(f"/api/playlists/{KEY}/run/preview", json={"videos": "all"}).status_code
        == 404
    )
