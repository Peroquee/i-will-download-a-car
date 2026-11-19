"""Download again (#138): what the filing rules do with a file that is still there, or not.

A finished job queued again runs through the same worker and the same filing as the first time.
For every kind the rule is pinned here: a file that is still in the library is left exactly as it
is (never overwritten, never copied as "name (1).ext" or "(2)"); a file that was deleted is filed
again. The podcast rule is "same name and same size = the same episode"."""

# ruff: noqa: F401, F811

from __future__ import annotations

import json

import pytest

from tests.unit.test_direct_jobs import World as DirectWorld
from tests.unit.test_organizer import MOVIE as TORRENT_MOVIE
from tests.unit.test_organizer import world as organizer_world
from tests.unit.test_podcast_jobs import World as PodcastWorld
from tests.unit.test_youtube_download import ID as YT_ID
from tests.unit.test_youtube_download import World as YoutubeWorld
from ytp import jobs

pytestmark = pytest.mark.unit


def again(db, job):
    """The person said yes: the same submit with `redownload=True` (what every route does)."""
    queued, outcome = jobs.submit_job(
        db, job.type, job.external_id, json.dumps(job.metadata), redownload=True
    )
    assert outcome == "requeued", outcome
    return queued


# --- YouTube ---------------------------------------------------------------------------------


@pytest.fixture
def youtube(tmp_path):
    world = YoutubeWorld(tmp_path)
    yield world
    world.db.close()


def test_a_youtube_video_that_is_still_filed_is_left_exactly_as_it_is(youtube):
    job = youtube.submit()
    assert youtube.worker().run_one() is True
    before = youtube.library()
    assert f"Blender/Big Buck Bunny [{YT_ID}].mp4" in before
    video = youtube.data / "Youtube" / f"Blender/Big Buck Bunny [{YT_ID}].mp4"
    video.write_bytes(b"the owner re-encoded this file")
    again(youtube.db, jobs.get_job(youtube.db, job.id))
    assert youtube.worker().run_one() is True
    assert youtube.status() == ("done", None)
    assert youtube.library() == before, "no second copy, no (1)"
    assert video.read_bytes() == b"the owner re-encoded this file", "never overwritten"


def test_a_youtube_video_that_was_deleted_is_filed_again(youtube):
    job = youtube.submit()
    youtube.worker().run_one()
    before = youtube.library()
    for path in (youtube.data / "Youtube").rglob("*"):
        if path.is_file():
            path.unlink()
    assert youtube.library() == []
    again(youtube.db, jobs.get_job(youtube.db, job.id))
    assert youtube.worker().run_one() is True
    assert youtube.status() == ("done", None)
    assert youtube.library() == before


# --- a direct file ---------------------------------------------------------------------------


@pytest.fixture
def direct(tmp_path):
    world = DirectWorld(tmp_path)
    yield world
    world.db.close()


def test_a_direct_file_that_is_still_filed_is_not_copied_again(direct):
    job = direct.queue()
    assert direct.worker().run_one() is True
    before = direct.tree("Serien")
    assert before == ["Tatort/Season 01/Tatort - S01E07.mp4"]
    again(direct.db, jobs.get_job(direct.db, job.id))
    assert direct.worker().run_one() is True
    assert direct.status(job.id) == ("done", None)
    assert direct.tree("Serien") == before, "the same name and size is 'already there': no copy"
    assert direct.leftovers() == []


def test_a_direct_file_that_was_deleted_is_filed_again(direct):
    job = direct.queue()
    direct.worker().run_one()
    (direct.tmp / "Serien/Tatort/Season 01/Tatort - S01E07.mp4").unlink()
    assert direct.tree("Serien") == []
    again(direct.db, jobs.get_job(direct.db, job.id))
    assert direct.worker().run_one() is True
    assert direct.status(job.id) == ("done", None)
    assert direct.tree("Serien") == ["Tatort/Season 01/Tatort - S01E07.mp4"]


def test_a_different_file_with_that_name_is_never_overwritten_when_downloading_again(direct):
    job = direct.queue()
    direct.worker().run_one()
    target = direct.tmp / "Serien/Tatort/Season 01/Tatort - S01E07.mp4"
    target.write_bytes(b"the owner's own, longer, edited version of it")
    again(direct.db, jobs.get_job(direct.db, job.id))
    direct.worker().run_one()
    status, reason = direct.status(job.id)
    assert status == "failed", "said so, like the first time (#91): not overwritten"
    assert "already exist" in reason
    assert target.read_bytes() == b"the owner's own, longer, edited version of it"
    assert direct.tree("Serien") == ["Tatort/Season 01/Tatort - S01E07.mp4"]


# --- a podcast episode -----------------------------------------------------------------------


@pytest.fixture
def podcast(tmp_path):
    world = PodcastWorld(tmp_path)
    yield world
    world.db.close()


def test_a_podcast_episode_that_is_still_there_is_not_filed_a_second_time(podcast):
    podcast.fetcher.files["https://cdn.example/new.mp3"] = b"ID3audio"
    job = podcast.queue()
    podcast.worker().run_one()
    assert podcast.tree() == ["Test Cast/2026-10-31 - Pilot.mp3"]
    again(podcast.db, jobs.get_job(podcast.db, job.id))
    assert podcast.worker().run_one() is True
    assert podcast.status(job.id) == ("done", None)
    assert podcast.tree() == ["Test Cast/2026-10-31 - Pilot.mp3"], "same name and size: no (2)"


def test_a_podcast_episode_that_was_deleted_is_filed_again(podcast):
    podcast.fetcher.files["https://cdn.example/new.mp3"] = b"ID3audio"
    job = podcast.queue()
    podcast.worker().run_one()
    (podcast.tmp / "Podcasts/Test Cast/2026-10-31 - Pilot.mp3").unlink()
    again(podcast.db, jobs.get_job(podcast.db, job.id))
    assert podcast.worker().run_one() is True
    assert podcast.tree() == ["Test Cast/2026-10-31 - Pilot.mp3"]


# --- a torrent (the organizer's own rule) ----------------------------------------------------


def test_a_torrent_whose_library_file_is_still_there_is_organized_again_without_a_copy(
    organizer_world,
):
    world = organizer_world
    world.make("rel/Movie.mkv", 100)
    world.run(TORRENT_MOVIE, "rel")
    before = world.tree("Filme")
    world.run(TORRENT_MOVIE, "rel")  # what the reconciler does for the re-queued job
    assert world.tree("Filme") == before
    assert len(before) == 1
    assert (world.downloads / "rel/Movie.mkv").stat().st_nlink == 2, "one link, not two copies"


def test_a_torrent_whose_library_file_was_deleted_is_linked_again(organizer_world):
    world = organizer_world
    world.make("rel/Movie.mkv", 100)
    world.run(TORRENT_MOVIE, "rel")
    (library_file,) = (world.data / "Filme").rglob("*.mkv")
    library_file.unlink()
    assert world.tree("Filme") == []
    world.run(TORRENT_MOVIE, "rel")
    assert len(world.tree("Filme")) == 1
