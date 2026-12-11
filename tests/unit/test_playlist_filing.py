"""A track or a video that came from a YouTube playlist (issue #156): the job carries the playlist,
a finished file is noted with its path for Jellyfin, and a music track is filed under what YouTube
Music itself says (artist, album, track) where the names are still the suggested ones."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from tests.helpers.youtube_jobs import record_embed_calls
from tests.unit.test_youtube_download import ID, INFO, World, fake_download
from ytp import jobs, playlist_files, playlist_store
from ytp.music import names_from_info
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE, YoutubeJobMetadata, job_external_id

PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
TOPIC = {
    **INFO,
    "title": "Daft Punk - One More Time (Official Video)",
    "channel": "Daft Punk - Topic",
    "artist": "Daft Punk, Romanthony",
    "album": "Discovery",
    "track": "One More Time",
}


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


def submit(world, target="video", **fields):
    meta = YoutubeJobMetadata(video_id=ID, target=target, playlist=PL, **fields)
    return jobs.submit_job(world.db, JOB_TYPE, job_external_id(ID, target), meta.to_json())[0]


def music(world, artist="Daft Punk", album="Singles", title=None, **fields):
    title = title or "Daft Punk - One More Time (Official Video)"
    return submit(
        world, "music", channel=artist, title=title, album=album, audio_only=True, **fields
    )


def rows(world, target):
    row = playlist_store.find(world.db, PL)
    return playlist_files.of_playlist(world.db, row.id, target) if row else []


# --- the job's playlist ----------------------------------------------------------------------


def test_a_job_can_carry_its_playlist_and_a_plain_one_looks_as_before():
    plain = YoutubeJobMetadata(video_id=ID, channel="A", title="T")
    assert "playlist" not in plain.to_json()
    meta = YoutubeJobMetadata(video_id=ID, channel="A", title="T", playlist=PL)
    assert f'"playlist":"{PL}"' in meta.to_json()


@pytest.mark.parametrize(
    "bad", ["", "x", "RDdQw4w9WgXcQ", "WL", "../../x", PL + "/..", "PL" + "a" * 100, " " + PL]
)
def test_a_playlist_that_is_no_playlist_id_is_refused(bad):
    with pytest.raises(ValidationError):
        YoutubeJobMetadata(video_id=ID, channel="A", title="T", playlist=bad)


# --- the names of a track of a playlist ------------------------------------------------------


GIVEN = ("Daft Punk", "Singles", "Big Video")  # the dialog's suggestion, nothing edited
FROM_YOUTUBE = ("Daft Punk", "Discovery", "One More Time")


@pytest.mark.parametrize(
    ("given", "info", "expected"),
    [
        # nothing edited: what YouTube Music says wins
        (GIVEN, TOPIC, FROM_YOUTUBE),
        # the artist list form
        (GIVEN, {**TOPIC, "artist": None, "artists": ["Daft Punk", "X"]}, FROM_YOUTUBE),
        # a name the person changed is never touched
        (("Mine", "Singles", "Big Video"), TOPIC, ("Mine", "Discovery", "One More Time")),
        (("Daft Punk", "Trip", "Big Video"), TOPIC, ("Daft Punk", "Trip", "One More Time")),
        (("Daft Punk", "Singles", "Mine"), TOPIC, ("Daft Punk", "Discovery", "Mine")),
        # no album from YouTube: it stays a single, never the playlist's name
        (GIVEN, {**TOPIC, "album": None}, ("Daft Punk", "Singles", "One More Time")),
        # nothing at all
        (GIVEN, {"title": "Big Video"}, GIVEN),
        # a name can never leave its folder
        (GIVEN, {**TOPIC, "artist": "AC/DC"}, ("AC-DC", "Discovery", "One More Time")),
    ],
)
def test_the_names_follow_youtube_music_where_they_were_only_suggested(given, info, expected):
    assert names_from_info(*given, ID, {**info, "title": "Big Video"}) == expected


def test_the_artist_of_a_normal_channel_is_the_suggestion_too():
    info = {"channel": "Blender", "title": "T", "artist": "Jan Morgenstern"}
    assert names_from_info("Blender", "Singles", "T", ID, info)[0] == "Jan Morgenstern"


# --- the filed files -------------------------------------------------------------------------


def test_a_track_of_a_playlist_is_filed_as_youtube_music_says_and_noted(world, monkeypatch):
    tagged = record_embed_calls(monkeypatch)
    job = music(world)
    world.worker(download=fake_download(("m4a", "jpg"), info=TOPIC)).run_one()
    assert world.status(job.id) == ("done", None)
    root = world.data / "Musik"
    filed = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
    assert filed == ["Daft Punk/Discovery/One More Time.m4a"]
    (_, tags, _) = tagged[0]
    assert (tags.artist, tags.album_artist, tags.album, tags.title) == (
        "Daft Punk", "Daft Punk", "Discovery", "One More Time",
    )  # fmt: skip
    (noted,) = rows(world, "music")
    assert (noted.job_id, noted.video_id, noted.relpath) == (
        job.id, ID, "Daft Punk/Discovery/One More Time.m4a",
    )  # fmt: skip
    assert noted.synced_at is None
    assert world.requested == ["Musik"], "Jellyfin is asked to look as for every download"


def test_without_an_album_from_youtube_the_track_is_a_single_under_the_artist(world, monkeypatch):
    record_embed_calls(monkeypatch)
    music(world)
    info = {**TOPIC, "album": None, "track": None}
    world.worker(download=fake_download(("m4a", "jpg"), info=info)).run_one()
    (noted,) = rows(world, "music")
    assert noted.relpath == "Daft Punk/Singles/Daft Punk - One More Time (Official Video).m4a"


def test_a_video_of_a_playlist_is_filed_by_channel_as_always_and_noted(world):
    job = submit(world, channel="Blender", title="Big Buck Bunny")
    world.worker().run_one()
    assert world.status(job.id) == ("done", None)
    (noted,) = rows(world, "video")
    assert noted.relpath in world.library()
    assert noted.relpath.endswith(".mp4")
    assert noted.relpath.startswith("Blender/")
    assert ID in noted.relpath
    assert playlist_store.find(world.db, PL).title == PL, "unknown title: the row is never nameless"


def test_a_playlist_row_that_is_known_keeps_its_title(world):
    playlist_store.remember(world.db, PL, "Mix of 2026", "DJ")
    submit(world, channel="Blender", title="Big Buck Bunny")
    world.worker().run_one()
    assert playlist_store.find(world.db, PL).title == "Mix of 2026"


def test_a_job_without_a_playlist_notes_nothing(world):
    meta = YoutubeJobMetadata(video_id=ID, channel="Blender", title="Big Buck Bunny")
    jobs.submit_job(world.db, JOB_TYPE, ID, meta.to_json())
    world.worker().run_one()
    assert world.db.query("SELECT * FROM playlist_files") == []
    assert world.db.query("SELECT * FROM playlists") == []


def test_a_podcast_episode_of_a_playlist_is_not_told_to_jellyfin(world, monkeypatch):
    record_embed_calls(monkeypatch)
    submit(world, "podcast", channel="Show", title="Episode", audio_only=True)
    world.worker(download=fake_download(("m4a", "jpg"))).run_one()
    assert world.db.query("SELECT * FROM playlist_files") == []


def test_a_note_that_fails_never_fails_the_job(world, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("the database says no")

    monkeypatch.setattr("ytp.youtube_jobs.record_playlist_file", broken)
    job = submit(world, channel="Blender", title="Big Buck Bunny")
    world.worker().run_one()
    assert world.status(job.id) == ("done", None)
    assert "Blender" in "".join(world.library())


def test_a_failed_download_notes_nothing(world):
    submit(world, channel="Blender", title="Big Buck Bunny")
    world.worker(download=fake_download(error=ProbeError("unavailable", "gone"))).run_one()
    assert world.db.query("SELECT * FROM playlist_files") == []


# --- a Spotify playlist (#162) ---------------------------------------------------------------

SPOTIFY = "spotify:37i9dQZF1DXcBWIGoYBM5M"


@pytest.mark.parametrize(
    "bad", ["spotify:short", "spotify:" + "a" * 23, "spotify:../../x", "Spotify:" + "a" * 22]
)
def test_a_spotify_playlist_key_must_be_the_22_character_id(bad):
    with pytest.raises(ValidationError):
        YoutubeJobMetadata(video_id=ID, channel="A", title="T", playlist=bad)


def test_a_track_of_a_spotify_playlist_keeps_the_spotify_album_and_is_noted(world, monkeypatch):
    record_embed_calls(monkeypatch)
    meta = YoutubeJobMetadata(
        video_id=ID,
        target="music",
        channel="Daft Punk",
        title="One More Time",
        album="Spotify Album",  # not "Singles": YouTube's own album name must not replace it
        audio_only=True,
        playlist=SPOTIFY,
    )
    job = jobs.submit_job(world.db, JOB_TYPE, job_external_id(ID, "music"), meta.to_json())[0]
    world.worker(download=fake_download(("m4a", "jpg"), info=TOPIC)).run_one()
    assert world.status(job.id) == ("done", None)
    row = playlist_store.find(world.db, SPOTIFY)
    (noted,) = playlist_files.of_playlist(world.db, row.id, "music")
    assert noted.relpath == "Daft Punk/Spotify Album/One More Time.m4a"


# --- where a file was filed, and the playlists that wanted it (#162, part 2) -------------------


def test_every_music_download_notes_where_it_was_filed(world, monkeypatch):
    record_embed_calls(monkeypatch)
    music(world)
    world.worker(download=fake_download(("m4a", "jpg"), info=TOPIC)).run_one()
    assert playlist_files.filed(world.db, ID, "music") == "Daft Punk/Discovery/One More Time.m4a"


def test_a_playlist_that_wanted_the_video_gets_the_file_when_the_job_is_done(world, monkeypatch):
    record_embed_calls(monkeypatch)
    other = playlist_store.remember(world.db, SPOTIFY, "Road trip", "Me")
    playlist_files.want(world.db, other.id, ID, "music", 7)
    music(world)  # the job of the video, from a YouTube playlist
    world.worker(download=fake_download(("m4a", "jpg"), info=TOPIC)).run_one()
    (wanted,) = playlist_files.of_playlist(world.db, other.id, "music")
    assert (wanted.relpath, wanted.position) == ("Daft Punk/Discovery/One More Time.m4a", 7)
    assert playlist_files.take_wants(world.db, ID, "music") == []
    # and the playlist the job came from has its own row for the same file
    (own,) = rows(world, "music")
    assert own.relpath == wanted.relpath


def test_the_position_of_a_spotify_track_is_kept_with_its_file(world, monkeypatch):
    record_embed_calls(monkeypatch)
    meta = YoutubeJobMetadata(
        video_id=ID,
        target="music",
        channel="Daft Punk",
        title="One More Time",
        album="Discovery",
        audio_only=True,
        playlist=SPOTIFY,
        playlist_position=12,
    )
    jobs.submit_job(world.db, JOB_TYPE, job_external_id(ID, "music"), meta.to_json())
    world.worker(download=fake_download(("m4a", "jpg"), info=TOPIC)).run_one()
    row = playlist_store.find(world.db, SPOTIFY)
    (noted,) = playlist_files.of_playlist(world.db, row.id, "music")
    assert noted.position == 12


@pytest.mark.parametrize("bad", [-1, 100_001, "x"])
def test_a_position_must_be_a_small_whole_number(bad):
    with pytest.raises(ValidationError):
        YoutubeJobMetadata(
            video_id=ID, channel="A", title="T", target="music", album="X", playlist_position=bad
        )
