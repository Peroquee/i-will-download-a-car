"""Polling a subscribed YouTube playlist (issue #156, part 4): only videos that are new since the
baseline are queued, with the names the listing gives, for everybody who follows; Shorts, streams
and videos the queue already knows are not; a video that left the playlist is only noted, after two
complete listings; a bot check is reported and recorded. Fake listing; nothing touches the
network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from ytp import accounts, jobs, playlist_subs
from ytp.channel_videos import PlaylistEntry, PlaylistListing
from ytp.db import Database
from ytp.feeds import FeedError
from ytp.playlist_poller import MAX_NEW_PER_LOOK, PlaylistPoller
from ytp.playlist_runs import PlaylistRuns
from ytp.video_filter import VideoTraits
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE, YoutubeJobMetadata, job_external_id

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"


def vid(n: int) -> str:
    return f"vid{n:08d}"


def entry(n: int, channel: str | None = None, **traits) -> PlaylistEntry:
    return PlaylistEntry(
        vid(n),
        f"Track {n}",
        channel if channel is not None else f"Artist {n % 2} - Topic",
        200,
        None,
        None,
        VideoTraits(duration=200, **traits),
    )


class FakeLister:
    def __init__(self, entries=()):
        self.entries = list(entries)
        self.title = "Mix of 2026"
        self.complete = True
        self.error: ProbeError | None = None
        self.asked = 0

    def list_playlist(self, playlist_id, limit):
        self.asked += 1
        if self.error is not None:
            raise self.error
        entries = list(self.entries)
        return PlaylistListing(self.title, "DJ", entries, len(entries), self.complete)


class FakeWorker:
    def __init__(self):
        self.woken = 0

    def wake(self):
        self.woken += 1


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "app.db")
    yield database
    database.close()


class Setup:
    def __init__(self, db, n=3, **options):
        self.db = db
        self.now = NOW
        self.lister = FakeLister([entry(i) for i in range(1, n + 1)])
        self.worker = FakeWorker()
        self.runs = PlaylistRuns(db, self.lister)
        self.alice = accounts.create_with_hash(db, "alice", "x", "user")
        self.bob = accounts.create_with_hash(db, "bob", "x", "user")
        known = [vid(i) for i in range(1, n + 1)]
        self.sub, _ = playlist_subs.subscribe(
            db, self.alice.id, PL, "Mix of 2026", "DJ", known, **options
        )
        playlist_subs.subscribe(db, self.bob.id, PL, "Mix of 2026", "DJ", [])
        self.poller = PlaylistPoller(
            db,
            self.runs,
            self.worker,
            poll_minutes=60,
            now=lambda: self.now,
            sleep=lambda seconds: None,
        )

    def poll(self):
        return self.poller.poll(playlist_subs.get(self.db, self.sub.id))

    def job(self, n, target="video"):
        return jobs.find_job(self.db, JOB_TYPE, job_external_id(vid(n), target))

    def add(self, *numbers, **kw):
        self.lister.entries += [entry(n, **kw) for n in numbers]

    def sub_now(self):
        return playlist_subs.get(self.db, self.sub.id)


@pytest.fixture
def setup(db):
    return Setup(db)


# --- what is new -----------------------------------------------------------------------------


def test_nothing_new_is_nothing_queued_and_the_baseline_is_never_loaded(setup):
    assert setup.poll() == 0
    assert jobs.list_jobs(setup.db) == []
    assert setup.sub_now().last_error is None
    assert setup.sub_now().last_checked is not None


def test_a_new_video_is_queued_with_the_names_of_the_listing_for_every_follower(setup):
    setup.add(4)
    assert setup.poll() == 1
    job = setup.job(4)
    meta = YoutubeJobMetadata.model_validate(job.metadata)
    assert (meta.video_id, meta.channel, meta.title, meta.target) == (
        vid(4), "Artist 0 - Topic", "Track 4", "video",
    )  # fmt: skip
    assert meta.playlist == PL
    assert meta.from_subscription is True
    assert meta.backcatalog is False, "a subscription's video is a normal job, not a paced one"
    assert job.backcatalog_run_id is None
    assert {j.id for j in jobs.queue_order(setup.db, setup.alice.id)} == {job.id}
    assert {j.id for j in jobs.queue_order(setup.db, setup.bob.id)} == {job.id}
    assert playlist_subs.videos(setup.db, setup.sub.id)[vid(4)].state == "queued"


def test_a_known_video_is_not_looked_at_twice(setup):
    setup.add(4)
    assert setup.poll() == 1
    assert setup.poll() == 0
    assert len(jobs.list_jobs(setup.db)) == 1


def test_new_videos_are_queued_in_the_playlists_order(setup):
    setup.add(4, 5, 6)
    assert setup.poll() == 3
    queued = [j.external_id for j in jobs.queue_order(setup.db)]
    assert queued == [vid(4), vid(5), vid(6)]


def test_shorts_streams_and_premieres_are_left_out_with_their_reason(db):
    s = Setup(db)
    s.add(4, media_type="short")
    s.add(5, live_status="is_live")
    s.add(6, live_status="is_upcoming")
    s.add(7, live_status="was_live")  # a finished stream is no download of a subscription
    s.add(8)
    assert s.poll() == 1
    assert s.job(8) is not None
    assert all(s.job(n) is None for n in (4, 5, 6, 7))
    rows = {
        r["video_id"]: (r["state"], r["reason"])
        for r in db.query("SELECT * FROM playlist_videos WHERE video_id <> ''")
    }
    assert rows[vid(4)] == ("skipped", "short")
    assert rows[vid(5)] == ("skipped", "live")
    assert rows[vid(6)] == ("skipped", "premiere")
    assert s.poll() == 0, "skipped ones are known: not judged again"


@pytest.mark.parametrize("status", ["done", "failed", "cancelled"])
def test_a_video_the_queue_already_knows_is_never_queued_again_by_a_poll(db, status):
    s = Setup(db)
    old, _ = jobs.submit_job(db, JOB_TYPE, vid(4), "{}", retry_failed=False)
    jobs.transition(
        db, old.id, status, expected=("queued",), error="x" if status == "failed" else None
    )
    s.add(4)
    assert s.poll() == 0
    assert jobs.get_job(db, old.id).status == status, "a poll never retries or redoes it"
    assert playlist_subs.videos(db, s.sub.id)[vid(4)].state == "queued"


def test_at_most_fifty_new_videos_a_look_and_the_rest_the_next_time(db):
    s = Setup(db)
    s.add(*range(10, 10 + MAX_NEW_PER_LOOK + 5))
    assert s.poll() == MAX_NEW_PER_LOOK
    assert s.poll() == 5
    assert s.poll() == 0


def test_music_is_a_track_per_artist_audio_only_and_a_single(db):
    s = Setup(db, target="music")
    s.add(4)
    assert s.poll() == 1
    meta = YoutubeJobMetadata.model_validate(s.job(4, "music").metadata)
    assert (meta.target, meta.audio_only, meta.channel, meta.album) == (
        "music", True, "Artist 0", "Singles",
    )  # fmt: skip
    assert s.job(4) is None, "no video job next to it"


def test_the_subscriptions_resolution_and_sponsorblock_reach_the_job(db):
    s = Setup(db, max_height=720, sponsorblock="remove")
    s.add(4)
    s.poll()
    meta = YoutubeJobMetadata.model_validate(s.job(4).metadata)
    assert (meta.max_height, meta.sponsorblock) == (720, "remove")


def test_a_renamed_playlist_gets_its_new_title(setup):
    setup.lister.title = "Mix of 2027"
    setup.poll()
    assert setup.sub_now().title == "Mix of 2027"


# --- videos that left ------------------------------------------------------------------------


def test_a_video_that_left_is_only_noted_after_two_looks_and_nothing_is_deleted(setup):
    setup.lister.entries.pop()  # video 3 is gone from the playlist
    setup.poll()
    assert playlist_subs.absent_ids(setup.db, setup.sub.id) == set()
    setup.poll()
    assert playlist_subs.absent_ids(setup.db, setup.sub.id) == {vid(3)}
    assert playlist_subs.dirty(setup.db) == [setup.sub.id], "the Jellyfin step looks once"
    assert jobs.list_jobs(setup.db) == [], "no job is made or removed for it"


def test_an_incomplete_listing_never_removes_anything(setup):
    setup.lister.entries.pop()
    setup.lister.complete = False
    for _ in range(4):
        setup.poll()
    assert playlist_subs.absent_ids(setup.db, setup.sub.id) == set()


def test_an_empty_listing_is_no_reason_to_remove_everything(setup):
    setup.lister.entries.clear()
    for _ in range(4):
        setup.poll()
    assert playlist_subs.absent_ids(setup.db, setup.sub.id) == set()


def test_a_video_that_comes_back_is_present_again(setup):
    setup.lister.entries.pop()
    setup.poll()
    setup.poll()
    setup.add(3)
    setup.poll()
    assert playlist_subs.absent_ids(setup.db, setup.sub.id) == set()
    assert jobs.list_jobs(setup.db) == [], "it was known: not queued as new"


# --- errors ----------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["bot_check", "network", "private", "not_found"])
def test_a_failed_listing_is_reported_recorded_and_counted(setup, kind):
    setup.lister.error = ProbeError(kind, f"message {kind}")
    with pytest.raises(FeedError) as error:
        setup.poll()
    assert (error.value.kind, error.value.message) == (kind, f"message {kind}")
    row = setup.sub_now()
    assert (row.last_error, row.poll_errors) == (f"message {kind}", 1)
    assert jobs.list_jobs(setup.db) == []
    setup.lister.error = None
    setup.poll()
    assert (setup.sub_now().last_error, setup.sub_now().poll_errors) == (None, 0)


# --- the schedule ----------------------------------------------------------------------------


def test_a_new_subscription_is_checked_at_once_and_then_after_its_interval(setup):
    setup.add(4)
    assert setup.poller.run_once().queued == 1
    assert setup.worker.woken == 1
    assert setup.poller.run_once().polled == 0
    setup.now = NOW + timedelta(minutes=30)
    assert setup.poller.run_once().polled == 0, "not before its interval"
    setup.now = NOW + timedelta(hours=3)
    assert setup.poller.run_once().polled == 1


def test_a_paused_default_interval_checks_nothing_by_itself_but_check_now_works(db):
    s = Setup(db)
    s.poller.poll_minutes = 0
    s.add(4)
    assert s.poller.run_once().polled == 0
    assert s.poller.poll_now(s.sub_now()) == 1
    assert s.worker.woken == 1


def test_a_disabled_subscription_is_not_polled(setup):
    with setup.db.transaction() as conn:
        conn.execute("UPDATE playlists SET enabled = 0 WHERE id = ?", (setup.sub.id,))
    assert setup.poller.run_once().polled == 0
    assert setup.lister.asked == 0


def test_the_poller_has_its_own_kind_and_key(setup):
    assert setup.poller.kind == "playlist"
    assert setup.poller._key(setup.sub_now()) == f"playlist:{setup.sub.id}"
    assert setup.poller.default_schedule().mode == "fixed"
