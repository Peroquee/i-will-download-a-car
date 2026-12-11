"""The Spotify import routes (issue #162): rights, the link, the three steps (read, match, queue),
the names the jobs get and what is refused. A fake reader and a fake YouTube search; no network."""

from __future__ import annotations

import json

import pytest

from tests.helpers.accounts_app import client_for, db_of, running
from tests.helpers.accounts_app import people as make_people
from tests.helpers.app import stop_download_workers
from ytp import jobs, playlist_store
from ytp.spotify import SpotifyError, SpotifyPlaylist, SpotifyTrack
from ytp.spotify_import import SpotifyImporter
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE

pytestmark = [pytest.mark.real_auth]

PLAYLIST = "37i9dQZF1DXcBWIGoYBM5M"
LINK = f"https://open.spotify.com/playlist/{PLAYLIST}"
LUCKY, HALO, GONE = "3sK8wGT43QFpWrvNQsrQya", "0VjIjW4GlUZAMYd2vXMi3b", "11dFghVXANMlKmJXsNCbNl"

TRACKS = (
    SpotifyTrack(LUCKY, "Get Lucky", ("Daft Punk", "Pharrell Williams"), 369.0),
    SpotifyTrack(HALO, "Halo", ("Beyoncé",), 261.0),
    SpotifyTrack(GONE, "An Unknown Song", ("Nobody",), 200.0),
)
ALBUMS = {LUCKY: "Random Access Memories", HALO: "", GONE: ""}
VIDEOS = {
    "Daft Punk - Get Lucky": [
        {
            "id": "luckyTopic1",
            "title": "Get Lucky",
            "channel": "Daft Punk - Topic",
            "duration": 369,
        },
        {"id": "luckyFan001", "title": "Daft Punk Get Lucky", "channel": "Fan", "duration": 369},
    ],
    "Beyoncé - Halo": [
        {"id": "haloOfficia", "title": "Beyoncé - Halo", "channel": "Beyoncé", "duration": 262},
    ],
}


class FakeReader:
    def __init__(self):
        self.error: SpotifyError | None = None
        self.total: int | None = None
        self.tracks = TRACKS

    def playlist(self, playlist_id):
        if self.error is not None:
            raise self.error
        return SpotifyPlaylist(playlist_id, "Road trip", "Some Person", self.tracks, self.total)

    def album(self, track_id):
        return ALBUMS.get(track_id, "")


class FakeSearch:
    def __init__(self):
        self.queries: list[str] = []
        self.fail = False

    def __call__(self, url, options, limit):
        query = url.split(":", 1)[1]
        self.queries.append(query)
        if self.fail:
            raise ProbeError("network", "down")
        return VIDEOS.get(query, [])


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
        client.reader = FakeReader()
        client.search = FakeSearch()
        client.app.state.spotify = SpotifyImporter(client.reader, client.search)
        client.app.state.youtube_worker = Woken()
        yield client


@pytest.fixture
def people(app_client):
    return make_people(app_client)


def read(who):
    reply = who.post("/api/spotify/playlist", json={"link": LINK})
    assert reply.status_code == 200, reply.text
    return reply.json()


def match_all(who):
    reply = who.post(
        "/api/spotify/match", json={"playlist": PLAYLIST, "tracks": [t.track_id for t in TRACKS]}
    )
    assert reply.status_code == 200, reply.text
    return {m["track_id"]: m for m in reply.json()["matches"]}


def queued_jobs(app_client):
    return [
        (
            job.external_id,
            json.loads(job.metadata) if isinstance(job.metadata, str) else job.metadata,
        )
        for job in jobs.list_jobs(db_of(app_client))
    ]


# --- rights and input --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        ("/api/spotify/playlist", {"link": LINK}),
        ("/api/spotify/match", {"playlist": PLAYLIST, "tracks": [LUCKY]}),
        ("/api/spotify/import", {"playlist": PLAYLIST}),
    ],
)
def test_every_route_needs_a_login(app_client, path, payload):
    assert client_for(app_client, None).post(path, json=payload).status_code == 401


def test_the_playlist_is_read_with_its_tracks_and_the_limit(app_client, people):
    got = read(people.alice)
    assert (got["playlist"], got["name"], got["owner"]) == (PLAYLIST, "Road trip", "Some Person")
    assert [t["title"] for t in got["tracks"]] == ["Get Lucky", "Halo", "An Unknown Song"]
    assert got["tracks"][0]["artists"] == ["Daft Punk", "Pharrell Williams"]
    assert (got["limit"], got["total"], got["truncated"]) == (100, None, False)


def test_a_cut_playlist_says_how_much_was_seen(app_client, people):
    app_client.reader.total = 500
    got = read(people.alice)
    assert (got["truncated"], got["total"], len(got["tracks"])) == (True, 500, 3)


@pytest.mark.parametrize(
    "link",
    ["", "https://example.com/playlist/" + PLAYLIST, "https://open.spotify.com/album/" + PLAYLIST],
)
def test_a_link_that_is_not_a_playlist_is_refused_with_422(app_client, people, link):
    reply = people.alice.post("/api/spotify/playlist", json={"link": link})
    assert reply.status_code == 422
    assert reply.json()["kind"] == "invalid"


@pytest.mark.parametrize(
    ("kind", "status"), [("not_found", 404), ("changed", 502), ("network", 502)]
)
def test_spotify_errors_are_reported_as_they_are(app_client, people, kind, status):
    app_client.reader.error = SpotifyError(kind, f"message for {kind}")
    reply = people.alice.post("/api/spotify/playlist", json={"link": LINK})
    assert reply.status_code == status
    assert reply.json() == {"detail": f"message for {kind}", "kind": kind}


def test_the_bodies_take_only_what_they_name(app_client, people):
    bad = [
        ("/api/spotify/playlist", {}),
        ("/api/spotify/playlist", {"link": LINK, "extra": 1}),
        ("/api/spotify/match", {"playlist": PLAYLIST, "tracks": []}),
        ("/api/spotify/match", {"playlist": PLAYLIST, "tracks": [LUCKY] * 11}),
        ("/api/spotify/match", {"playlist": "short", "tracks": [LUCKY]}),
        ("/api/spotify/match", {"playlist": PLAYLIST, "tracks": ["../etc"]}),
        ("/api/spotify/import", {"playlist": PLAYLIST, "tracks": ["x"]}),
    ]
    for path, payload in bad:
        assert people.alice.post(path, json=payload).status_code == 422, (path, payload)


# --- matching ----------------------------------------------------------------------------------


def test_each_track_gets_its_video_its_album_or_not_found(app_client, people):
    read(people.alice)
    got = match_all(people.alice)
    assert got[LUCKY]["video"]["id"] == "luckyTopic1"  # the Topic channel beats the fan upload
    assert got[LUCKY]["album"] == "Random Access Memories"
    assert got[HALO]["video"]["id"] == "haloOfficia"
    assert got[GONE]["video"] is None
    assert got[GONE]["error"] == ""
    assert app_client.search.queries.count("Nobody - An Unknown Song") == 1
    assert "Nobody - An Unknown Song (Audio)" in app_client.search.queries  # the second try


def test_a_search_that_failed_is_marked_and_asked_again_next_time(app_client, people):
    read(people.alice)
    app_client.search.fail = True
    got = match_all(people.alice)
    assert got[LUCKY]["video"] is None
    assert got[LUCKY]["error"] == "search"
    app_client.search.fail = False
    assert match_all(people.alice)[LUCKY]["video"]["id"] == "luckyTopic1"


def test_a_match_before_the_playlist_was_read_is_expired(app_client, people):
    reply = people.alice.post("/api/spotify/match", json={"playlist": PLAYLIST, "tracks": [LUCKY]})
    assert reply.status_code == 409
    assert reply.json()["kind"] == "expired"


# --- queueing ----------------------------------------------------------------------------------


def test_the_import_queues_audio_only_music_jobs_named_from_spotify(app_client, people):
    read(people.alice)
    match_all(people.alice)
    reply = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert reply.status_code == 201, reply.text
    assert reply.json() == {"queued": 2, "duplicates": 0, "playlist": "Road trip", "paced": False}
    by_key = dict(queued_jobs(app_client))
    lucky = by_key["luckyTopic1@music"]
    assert lucky["channel"] == "Daft Punk"  # the Topic channel's artist
    assert lucky["title"] == "Get Lucky"
    assert lucky["album"] == "Random Access Memories"
    assert lucky["target"] == "music"
    assert lucky["audio_only"] is True
    assert lucky["playlist"] == f"spotify:{PLAYLIST}"
    halo = by_key["haloOfficia@music"]
    assert halo["channel"] == "Beyoncé"  # not a Topic channel: the first Spotify artist
    assert halo["album"] == "Singles"  # Spotify had none
    assert app_client.app.state.youtube_worker.count == 2
    row = playlist_store.find(db_of(app_client), f"spotify:{PLAYLIST}")
    assert (row.title, row.owner_name) == ("Road trip", "Some Person")


def test_jobs_are_queued_in_the_playlists_order(app_client, people):
    read(people.alice)
    match_all(people.alice)
    people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    ids = [(job.id, job.external_id) for job in jobs.list_jobs(db_of(app_client))]
    assert [key for _, key in sorted(ids)] == ["luckyTopic1@music", "haloOfficia@music"]


def test_only_the_chosen_tracks_are_queued_and_a_second_import_is_all_duplicates(
    app_client, people
):
    read(people.alice)
    match_all(people.alice)
    one = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST, "tracks": [HALO]})
    assert one.json()["queued"] == 1
    both = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert both.json() == {"queued": 1, "duplicates": 1, "playlist": "Road trip", "paced": False}


def test_nothing_matched_is_a_409_not_an_empty_success(app_client, people):
    read(people.alice)
    reply = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert reply.status_code == 409
    assert reply.json()["kind"] == "nothing"
    assert queued_jobs(app_client) == []


def test_an_import_after_the_memory_ran_out_asks_to_read_again(app_client, people):
    reply = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert reply.status_code == 409
    assert reply.json()["kind"] == "expired"


def test_the_job_belongs_to_the_account_that_started_it(app_client, people):
    read(people.bob)
    match_all(people.bob)
    people.bob.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert "Get Lucky" in people.bob.get("/api/jobs").text
    assert "Get Lucky" not in people.alice.get("/api/jobs").text
    assert JOB_TYPE == "youtube"


# --- paced import from PACED_FROM videos on (#156 rule) ----------------------------------------


def _many(n: int, known_ids: tuple[int, ...] = ()):
    """A reader of n tracks whose search always finds exactly one video per track."""
    tracks = tuple(
        SpotifyTrack(f"{i:022d}", f"Song {i}", (f"Artist {i}",), 200.0) for i in range(n)
    )

    class Search:
        def __call__(self, url, options, limit):
            query = url.split(":", 1)[1]
            number = int(query.split("Song ")[1].split(" ")[0].split(")")[0])
            return [
                {
                    "id": f"vid{number:08d}",
                    "title": f"Artist {number} - Song {number}",
                    "channel": f"Artist {number}",
                    "duration": 200,
                }
            ]

    return tracks, Search()


def _prepare(app_client, people, n, known=()):
    tracks, search = _many(n)
    app_client.reader.tracks = tracks
    app_client.app.state.spotify = SpotifyImporter(app_client.reader, search)
    for number in known:  # a video the queue knows already
        meta = json.dumps(
            {
                "type": "youtube",
                "video_id": f"vid{number:08d}",
                "channel": "X",
                "title": "T",
                "target": "music",
                "audio_only": True,
                "album": "A",
            }
        )
        jobs.submit_job(db_of(app_client), JOB_TYPE, f"vid{number:08d}@music", meta)
    read(people.alice)
    for start in range(0, n, 10):
        reply = people.alice.post(
            "/api/spotify/match",
            json={"playlist": PLAYLIST, "tracks": [t.track_id for t in tracks[start : start + 10]]},
        )
        assert reply.status_code == 200, reply.text


def _runs(app_client):
    return app_client.app.state.playlist_runs


def test_49_new_tracks_are_queued_at_once_without_a_run(app_client, people):
    _prepare(app_client, people, 49)
    reply = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert reply.status_code == 201, reply.text
    assert reply.json() == {"queued": 49, "duplicates": 0, "playlist": "Road trip", "paced": False}
    assert len(jobs.list_jobs(db_of(app_client))) == 49
    row = playlist_store.find(db_of(app_client), f"spotify:{PLAYLIST}")
    from ytp import backcatalog

    assert backcatalog.get_playlist_run(db_of(app_client), row.id) is None


def test_50_new_tracks_become_a_paced_run_and_no_job_is_made_at_once(app_client, people):
    _prepare(app_client, people, 50)
    reply = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert reply.status_code == 201, reply.text
    data = reply.json()
    assert (data["paced"], data["queued"], data["total"]) == (True, 0, 50)
    assert data["run"]["status"] == "running"
    assert data["run"]["total"] == 50
    assert jobs.list_jobs(db_of(app_client)) == []  # the run queues them a few at a time later
    from ytp import backcatalog

    row = playlist_store.find(db_of(app_client), f"spotify:{PLAYLIST}")
    assert (row.title, row.owner_name) == ("Road trip", "Some Person")
    run = backcatalog.get_playlist_run(db_of(app_client), row.id)
    assert run.total == 50
    assert run.started_by == people.alice_id


def test_a_run_queues_its_tracks_as_spotify_music_in_the_playlists_order(app_client, people):
    _prepare(app_client, people, 50)
    people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    from ytp import backcatalog

    db = db_of(app_client)
    row = playlist_store.find(db, f"spotify:{PLAYLIST}")
    run = backcatalog.get_playlist_run(db, row.id)
    first = db.query(
        "SELECT video_id, payload FROM backcatalog_videos WHERE run_id = ? ORDER BY position",
        (run.id,),
    )
    assert [r["video_id"] for r in first][:3] == ["vid00000000", "vid00000001", "vid00000002"]
    job_id = _runs(app_client).queue(
        run, first[0]["video_id"], first[0]["payload"], [people.alice_id]
    )
    meta = jobs.get_job(db, job_id).metadata
    meta = json.loads(meta) if isinstance(meta, str) else meta
    assert meta["playlist"] == f"spotify:{PLAYLIST}"
    assert (meta["target"], meta["audio_only"], meta["album"]) == ("music", True, "Singles")
    assert meta["channel"] == "Artist 0"
    assert meta["backcatalog"] is True


def test_known_videos_do_not_count_toward_the_threshold(app_client, people):
    _prepare(app_client, people, 60, known=range(11))  # 49 new ones
    reply = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert reply.json()["paced"] is False
    assert reply.json()["queued"] == 49
    assert reply.json()["duplicates"] == 11


def test_the_preview_is_the_confirmation_of_a_paced_import(app_client, people):
    _prepare(app_client, people, 55, known=(0, 1))
    reply = people.alice.post("/api/spotify/import/preview", json={"playlist": PLAYLIST})
    assert reply.status_code == 200, reply.text
    data = reply.json()
    assert (data["count"], data["known"], data["listed"], data["paced_from"]) == (53, 2, 55, 50)
    assert data["estimate_bytes"]
    assert data["rate_limit"]
    assert (
        len(jobs.list_jobs(db_of(app_client))) == 2
    )  # only the two known ones: looking queues nothing


def test_a_second_run_of_the_same_playlist_is_refused_while_the_first_runs(app_client, people):
    _prepare(app_client, people, 50)
    assert people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST}).status_code == 201
    again = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert again.status_code == 409
    assert again.json()["kind"] == "active"


def test_the_run_has_the_playlist_run_controls_under_its_key_for_its_starter_only(
    app_client, people
):
    _prepare(app_client, people, 50)
    people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    path = f"/api/playlists/spotify:{PLAYLIST}/run"
    assert people.alice.get(path).json()["run"]["total"] == 50
    assert people.bob.get(path).status_code == 404
    assert people.alice.post(path + "/pause").json()["run"]["status"] == "paused"
    assert people.alice.post(path + "/continue").json()["run"]["status"] == "running"
    assert people.alice.get("/api/playlists/spotify:short/run").status_code == 404


def test_a_track_whose_video_is_known_still_joins_the_jellyfin_playlist(app_client, people):
    from ytp import playlist_files

    db = db_of(app_client)
    meta = json.dumps(
        {
            "type": "youtube",
            "video_id": "luckyTopic1",
            "channel": "Daft Punk",
            "title": "Get Lucky",
            "target": "music",
            "audio_only": True,
            "album": "Random Access Memories",
        }
    )
    job, _ = jobs.submit_job(db, JOB_TYPE, "luckyTopic1@music", meta)
    playlist_files.note_filed(db, "luckyTopic1", "music", "Daft Punk/RAM/Get Lucky.m4a", job.id)
    read(people.alice)
    match_all(people.alice)
    reply = people.alice.post("/api/spotify/import", json={"playlist": PLAYLIST})
    assert reply.json() == {"queued": 1, "duplicates": 1, "playlist": "Road trip", "paced": False}
    row = playlist_store.find(db, f"spotify:{PLAYLIST}")
    (file,) = playlist_files.of_playlist(db, row.id, "music")
    assert (file.video_id, file.relpath, file.position) == (
        "luckyTopic1",
        "Daft Punk/RAM/Get Lucky.m4a",
        0,
    )
