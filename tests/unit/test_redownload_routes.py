"""Download again (#138): every route that starts a download answers a finished duplicate the same
way (`can_redownload`) and queues it once more with `"redownload": true`: the YouTube form's
route and every kind of the search (magnet, .torrent file, YouTube, direct). The podcast episode
routes are tested next to their other tests (test_search_podcasts), the job list in
test_redownload. The same wake-up, the same job, the same owner as a first download."""

# ruff: noqa: F401, F811

from __future__ import annotations

import pytest

from tests.unit.test_cancel_jobs import torrent
from tests.unit.test_search_download_api import (
    MAGNET_HASH,
    MOVIE,
    TORRENT_HASH,
    fake_qbit,
    post,
    rows,
    world,
)
from tests.unit.test_youtube_download import client as youtube_client
from tests.unit.test_youtube_download import post as youtube_post
from tests.unit.test_youtube_download import wait_for
from ytp import jobs

pytestmark = pytest.mark.unit

# (item id, target, metadata, the job type, the kind a worker is woken for or None for qBittorrent)
SEARCH_KINDS = {
    "magnet": ("magnet1", "movies", MOVIE),
    "torrent-file": ("file1", "audiobooks", {"author": "A", "title": "T"}),
    "youtube": ("video1", "video", {"channel": "Blender", "title": "Big Buck Bunny"}),
    "direct": ("direct1", "series", {"season": 1, "episode": 7}),
}


def finish(world, job_id=1):
    assert jobs.transition(world.app.state.db, job_id, "done", expected=("queued",))


@pytest.mark.parametrize("kind", sorted(SEARCH_KINDS))
def test_every_search_kind_asks_first_and_queues_again_on_yes(world, kind):
    item, target, metadata = SEARCH_KINDS[kind]
    first = post(world, item_id=item, target=target, metadata=metadata)
    assert first.status_code == 201, first.text
    finish(world)
    woken_before = dict(world.woken)
    adds_before = len(world.qbit.calls("torrents/add"))

    asked = post(world, item_id=item, target=target, metadata=metadata)
    assert asked.status_code == 200
    assert asked.json()["duplicate"] is True
    assert asked.json()["can_redownload"] is True
    assert asked.json()["status"] == "done"
    assert world.woken == woken_before, "asking starts nothing"
    assert len(world.qbit.calls("torrents/add")) == adds_before, "asking adds nothing"
    assert rows(world)[0]["status"] == "done"

    world.qbit.torrents = []  # qBittorrent no longer has it: a real new download
    yes = post(world, item_id=item, target=target, metadata=metadata, redownload=True)
    assert yes.status_code == 201, yes.text
    assert yes.json()["duplicate"] is False
    assert yes.json()["status"] == "queued"
    assert yes.json()["id"] == first.json()["id"], "the same job, queued again"
    assert [r["status"] for r in rows(world)] == ["queued"]
    if kind in ("magnet", "torrent-file"):
        assert len(world.qbit.calls("torrents/add")) == adds_before + 1
    else:
        woken = "youtube" if kind == "youtube" else "direct"
        assert world.woken[woken] == woken_before[woken] + 1


@pytest.mark.parametrize("kind", sorted(SEARCH_KINDS))
def test_a_job_that_waits_is_never_started_a_second_time_not_even_when_asked(world, kind):
    item, target, metadata = SEARCH_KINDS[kind]
    post(world, item_id=item, target=target, metadata=metadata)
    woken_before = dict(world.woken)
    adds_before = len(world.qbit.calls("torrents/add"))
    answer = post(world, item_id=item, target=target, metadata=metadata, redownload=True)
    assert answer.status_code == 200
    assert answer.json()["duplicate"] is True
    assert answer.json()["can_redownload"] is False
    assert world.woken == woken_before
    assert len(world.qbit.calls("torrents/add")) == adds_before


def test_a_torrent_that_qbittorrent_still_has_is_not_added_again_by_the_search(world):
    post(world, item_id="magnet1", target="movies")
    finish(world)
    world.qbit.torrents = [torrent(hash_=MAGNET_HASH, state="uploading", progress=1.0)]
    yes = post(world, item_id="magnet1", target="movies", redownload=True)
    assert yes.status_code == 201, yes.text
    assert len(world.qbit.calls("torrents/add")) == 1, "only the first time"
    assert rows(world)[0]["status"] == "queued"


def test_a_torrent_file_that_qbittorrent_still_has_is_not_uploaded_again(world):
    meta = {"author": "A", "title": "T"}
    post(world, item_id="file1", target="audiobooks", metadata=meta)
    finish(world)
    world.qbit.torrents = [torrent(hash_=TORRENT_HASH, state="error", progress=1.0)]
    yes = post(world, item_id="file1", target="audiobooks", metadata=meta, redownload=True)
    assert yes.status_code == 201, yes.text
    assert len(world.qbit.calls("torrents/add")) == 1
    assert len(world.qbit.calls("torrents/recheck")) == 1, "an error state is re-checked"


def test_the_new_request_priority_is_the_one_stored(world):
    meta = {"channel": "Blender", "title": "Big Buck Bunny"}
    post(world, item_id="video1", target="video", metadata=meta, high_priority=True)
    finish(world)
    post(world, item_id="video1", target="video", metadata=meta, redownload=True)
    assert rows(world)[0]["priority"] == 0, "a person asked for a normal download"


def test_redownload_must_be_a_boolean_in_every_search_body(world):
    answer = post(world, item_id="magnet1", target="movies", redownload="yes")
    assert answer.status_code == 422
    assert rows(world) == []


# --- the YouTube form's route ----------------------------------------------------------------


def test_the_youtube_route_asks_first_and_queues_again_on_yes(youtube_client):
    first = youtube_post(youtube_client)
    assert first.status_code == 201
    wait_for(youtube_client, "done")
    asked = youtube_post(youtube_client)
    assert asked.status_code == 200
    assert asked.json()["duplicate"] is True
    assert asked.json()["can_redownload"] is True
    yes = youtube_post(youtube_client, redownload=True)
    assert yes.status_code == 201, yes.text
    assert yes.json()["duplicate"] is False
    assert yes.json()["id"] == first.json()["id"]
    wait_for(youtube_client, "done")  # the worker ran it again


def test_the_youtube_route_never_runs_a_waiting_job_twice(youtube_client):
    youtube_client.app.state.youtube_worker.wake = lambda: None  # keep it queued
    first = youtube_post(youtube_client)
    again = youtube_post(youtube_client, redownload=True)
    assert again.status_code == 200
    assert again.json()["duplicate"] is True
    assert again.json()["can_redownload"] is False
    assert first.json()["id"] == again.json()["id"]
