# ruff: noqa: E501
"""A big playlist, downloaded paced (issue #156): the preview (what a run would take: Shorts and
known videos left out, the selection, the estimate), the names the server derives from its own
listing (a video's channel, a music track's artist without " - Topic", Singles, the one override),
the pacing and the order, the options every job carries, one run per playlist, the pauses and a
restart. The pacing itself is the back catalogue's (#137); these tests pin what the playlist adds."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.helpers.clock import DatetimeClock
from ytp import accounts, backcatalog, jobs, playlist_store, subscriptions
from ytp.backcatalog import PAUSE_HOURS, WAITING_MAX, BackcatalogManager, RunActive
from ytp.channel_videos import PlaylistEntry, PlaylistListing
from ytp.db import Database
from ytp.playlist_runs import (
    PACED_FROM,
    SINGLES,
    NothingToDownload,
    PlaylistRuns,
    RunOptions,
)
from ytp.video_filter import VideoTraits
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE, YoutubeJobMetadata, job_external_id

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
PLAYLIST = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"


def vid(n: int) -> str:
    return f"vid{n:08d}"  # 11 characters


def entry(n: int, duration: int = 200, channel: str | None = None, **traits) -> PlaylistEntry:
    return PlaylistEntry(
        vid(n),
        f"Track {n}",
        channel if channel is not None else f"Artist {n % 2} - Topic",
        duration,
        None,
        None,
        VideoTraits(duration=duration, **traits),
    )


class FakeLister:
    """The `list_playlist` of a ChannelLister: the entries, or an error; every call counted."""

    def __init__(self, entries=(), title="Mix of 2026", owner="DJ Owner"):
        self.entries = list(entries)
        self.title = title
        self.owner = owner
        self.error: ProbeError | None = None
        self.asked: list[tuple[str, int]] = []

    def list_playlist(self, playlist_id, limit):
        self.asked.append((playlist_id, limit))
        if self.error is not None:
            raise self.error
        return PlaylistListing(self.title, self.owner, list(self.entries), len(self.entries), True)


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
    def __init__(self, db, entries=()):
        self.db = db
        self.clock = DatetimeClock(NOW)
        self.worker = FakeWorker()
        self.lister = FakeLister(entries)
        self.free = 100 * 1024**3
        self.alice = accounts.create_with_hash(db, "alice", "x", "user")
        self.runs = PlaylistRuns(
            db,
            self.lister,
            clock=self.clock,
            disk_path="/media",
            usage=lambda path: SimpleNamespace(free=self.free),
        )
        self.manager = self.new_manager()

    def new_manager(self) -> BackcatalogManager:
        return BackcatalogManager(
            self.db,
            subscriptions.get,
            self.worker,
            clock=self.clock,
            disk_path="/media",
            usage=lambda path: SimpleNamespace(free=self.free),
            playlists=self.runs,
        )

    def later(self, **delta) -> None:
        self.clock.advance(timedelta(**delta))

    def start(self, selection="all", **options):
        return self.runs.start(PLAYLIST, selection, RunOptions(**options), self.alice.id)

    def run(self):
        row = playlist_store.find(self.db, PLAYLIST)
        return backcatalog.get_playlist_run(self.db, row.id)

    def queued_jobs(self):
        return [job for job in jobs.queue_order(self.db) if job.backcatalog_run_id is not None]

    def finish(self, job, status="done", **kw):
        assert jobs.transition(self.db, job.id, status, expected=("queued", "downloading"), **kw)

    def job_of(self, n: int, target="video"):
        return jobs.find_job(self.db, JOB_TYPE, job_external_id(vid(n), target))

    def meta(self, n: int, target="video") -> dict:
        return self.job_of(n, target).metadata


@pytest.fixture
def setup(db):
    return Setup(db, [entry(n) for n in range(1, 9)])


# --- the preview --------------------------------------------------------------------------------


def test_the_preview_drops_shorts_streams_premieres_and_everything_the_queue_knows(db):
    entries = [
        entry(1), entry(2), entry(3),
        entry(4, media_type="short"),
        entry(5, live_status="is_live"),
        entry(6, live_status="is_upcoming"),
        entry(7),  # a done job
        entry(8),  # a failed job: known, in ANY state
        entry(9, duration=0),  # the listing does not say how long
        entry(10, live_status="was_live", duration=3600),  # a finished stream stays (the popup)
    ]  # fmt: skip
    s = Setup(db, entries)
    for n, status in ((7, "done"), (8, "failed")):
        job, _ = jobs.submit_job(db, JOB_TYPE, vid(n), "{}", retry_failed=False)
        jobs.transition(
            db, job.id, status, expected=("queued",), error="x" if status == "failed" else None
        )
    found = s.runs.preview(PLAYLIST, "all", RunOptions())
    assert [c.video_id for c in found.candidates] == [vid(n) for n in (1, 2, 3, 9, 10)]
    assert found.listed == 10
    assert found.known == 2
    assert found.skipped == {"live": 1, "premiere": 1, "short": 1}
    assert found.estimate_partial is True
    answer = found.as_dict(free_bytes=123)
    assert answer["count"] == 5
    assert answer["free_bytes"] == 123
    assert answer["paced_from"] == PACED_FROM == 50
    assert jobs.queue_order(db) == [], "a preview writes nothing"
    assert playlist_store.find(db, PLAYLIST) is None


def test_the_known_check_is_per_target_a_video_and_a_track_are_different_jobs(db):
    s = Setup(db, [entry(1), entry(2)])
    jobs.submit_job(db, JOB_TYPE, vid(1), "{}", retry_failed=False)  # the video of #1
    assert s.runs.preview(PLAYLIST, "all", RunOptions()).known == 1
    music = s.runs.preview(PLAYLIST, "all", RunOptions(target="music", audio_only=True))
    assert music.known == 0
    assert [c.video_id for c in music.candidates] == [vid(1), vid(2)]


def test_a_selection_takes_only_those_in_the_playlists_order_and_counts_the_missing(setup):
    s = setup
    found = s.runs.preview(PLAYLIST, (vid(5), vid(2), "gone0000001"), RunOptions())
    assert [c.video_id for c in found.candidates] == [vid(2), vid(5)], "the playlist's order"
    assert found.missing == 1


def test_the_estimate_follows_the_height_and_audio_only(db):
    s = Setup(db, [entry(n, duration=600) for n in range(1, 4)])
    low = s.runs.preview(PLAYLIST, "all", RunOptions(max_height=360)).estimate_bytes
    high = s.runs.preview(PLAYLIST, "all", RunOptions(max_height=1080)).estimate_bytes
    audio = s.runs.preview(PLAYLIST, "all", RunOptions(target="music", audio_only=True))
    assert low < high
    assert audio.estimate_bytes < low
    assert high == int(3 * 600 * 4.5 * 125_000)


def test_the_listing_is_asked_once_for_the_preview_and_the_start_and_again_when_it_is_old(setup):
    s = setup
    s.runs.preview(PLAYLIST, "all", RunOptions())
    s.start()
    assert len(s.lister.asked) == 1, "the confirmation and Start share one listing"
    assert s.lister.asked[0][1] == 5000
    s.later(minutes=11)
    s.runs.preview(PLAYLIST, "all", RunOptions())
    assert len(s.lister.asked) == 2


def test_a_bot_check_in_the_listing_is_reported_as_it_is_and_nothing_is_stored(setup):
    s = setup
    s.lister.error = ProbeError("bot_check", "YouTube asks for a check")
    with pytest.raises(ProbeError) as error:
        s.start()
    assert error.value.kind == "bot_check"
    assert playlist_store.find(s.db, PLAYLIST) is None


# --- the names come from the server's listing ---------------------------------------------------


def test_a_video_is_filed_under_its_own_channel_with_its_own_title(db):
    s = Setup(db, [entry(1, channel="Chan A"), entry(2, channel="Chan/B"), entry(3, channel="")])
    s.start()
    s.manager.tick()
    assert s.meta(1) == {
        "type": "youtube", "video_id": vid(1), "channel": "Chan A", "title": "Track 1",
        "backcatalog": True, "playlist": PLAYLIST,
    }  # fmt: skip
    assert s.meta(2)["channel"] == "Chan-B", "a slash can never leave the folder"
    assert s.meta(3)["channel"] == "DJ Owner", "no channel: the playlist's owner"


def test_music_is_filed_per_artist_without_topic_and_without_an_album_as_singles(setup):
    s = setup
    s.start(target="music", audio_only=True)
    s.manager.tick()
    meta = s.meta(1, "music")
    assert (meta["channel"], meta["album"], meta["target"]) == ("Artist 1", SINGLES, "music")
    assert meta["audio_only"] is True
    assert "Mix of 2026" not in json.dumps(meta), "the playlist's name is never an album"
    assert s.meta(2, "music")["channel"] == "Artist 0"


def test_the_dialogs_override_replaces_the_folder_artist_and_album_for_every_video(setup):
    s = setup
    s.start(target="music", audio_only=True, channel="Various", album="Road trip")
    s.manager.tick()
    for n in (1, 2, 3):
        meta = s.meta(n, "music")
        assert (meta["channel"], meta["album"]) == ("Various", "Road trip")


def test_the_options_of_the_dialog_reach_every_job(setup):
    s = setup
    s.start(max_height=720, sponsorblock="remove")
    s.manager.tick()
    for job in s.queued_jobs():
        meta = YoutubeJobMetadata.model_validate(job.metadata)
        assert (meta.max_height, meta.sponsorblock, meta.backcatalog) == (720, "remove", True)
        assert meta.from_subscription is False, "a member-only failure shows to the person"


# --- the run: pacing, order, owners ---------------------------------------------------------------


def test_the_run_queues_a_few_at_a_time_in_the_playlists_order_for_the_starter(setup):
    s = setup
    run = s.start()
    assert (run.total, run.status, run.started_by) == (8, "running", s.alice.id)
    assert run.playlist_ref is not None
    assert run.subscription_id is None
    assert run.mediathek_id is None
    assert s.manager.tick() == WAITING_MAX
    assert [j.external_id for j in s.queued_jobs()] == [vid(1), vid(2), vid(3)]
    visible = {job.id for job in jobs.queue_order(s.db, s.alice.id)}
    for job in s.queued_jobs():
        assert job.backcatalog_run_id == run.id
        assert job.id in visible, "the jobs are the starter's: they see them in their list"
    assert jobs.queue_order(s.db, s.alice.id + 1) == [], "and nobody else's"
    assert s.worker.woken >= 1


def test_the_pacing_refills_as_jobs_finish_and_the_run_ends_when_everything_is_done(setup):
    s = setup
    s.start()
    s.manager.tick()
    s.finish(s.job_of(1))
    assert s.manager.tick() == 1
    assert [j.external_id for j in s.queued_jobs()] == [vid(2), vid(3), vid(4)]
    for n in range(2, 9):
        s.finish(s.job_of(n))
        s.manager.tick()
    assert s.run().status == "done"
    view = backcatalog.view(s.db, s.run())
    assert (view["done"], view["failed"], view["total"]) == (8, 0, 8)


def test_a_video_the_queue_got_since_the_listing_is_settled_not_queued_twice(setup):
    s = setup
    s.start()
    mine, _ = jobs.submit_job(s.db, JOB_TYPE, vid(1), "{}", retry_failed=False)  # by a person
    s.manager.tick()
    assert s.job_of(1).id == mine.id
    assert s.job_of(1).backcatalog_run_id is None, "not the run's job"
    assert [j.external_id for j in s.queued_jobs()] == [vid(2), vid(3), vid(4)]


def test_a_stored_video_that_is_unreadable_is_settled_and_the_rest_goes_on(setup):
    s = setup
    s.start()
    with s.db.transaction() as conn:
        conn.execute(
            "UPDATE backcatalog_videos SET payload = ? WHERE video_id = ?", ("{not json", vid(1))
        )
        conn.execute(
            "UPDATE backcatalog_videos SET payload = ? WHERE video_id = ?",
            ('{"channel": "", "title": "x", "target": "video"}', vid(2)),
        )
    s.manager.tick()
    assert s.job_of(1) is None
    assert s.job_of(2) is None
    assert [j.external_id for j in s.queued_jobs()] == [vid(3), vid(4), vid(5)]


# --- one run per playlist ------------------------------------------------------------------------


def test_a_playlist_has_one_run_at_a_time_and_a_cancelled_one_can_be_replaced(setup):
    s = setup
    s.start()
    with pytest.raises(RunActive):
        s.start()
    s.manager.tick()
    removed = backcatalog.cancel(s.db, s.run())
    assert removed == WAITING_MAX
    assert s.queued_jobs() == []
    again = s.start()
    assert (again.status, again.total) == ("running", 8)


def test_nothing_to_download_is_its_own_answer_and_stores_no_run(db):
    s = Setup(db, [entry(1, media_type="short"), entry(2)])
    jobs.submit_job(db, JOB_TYPE, vid(2), "{}", retry_failed=False)
    with pytest.raises(NothingToDownload):
        s.start()
    assert playlist_store.find(db, PLAYLIST) is None, "no row and no run for nothing"


def test_the_playlist_row_keeps_its_title_and_follows_a_rename(setup):
    s = setup
    s.start()
    assert playlist_store.find(s.db, PLAYLIST).title == "Mix of 2026"
    backcatalog.cancel(s.db, s.run())
    s.lister.title = "Mix of 2027"
    s.later(minutes=11)
    s.start()
    row = playlist_store.find(s.db, PLAYLIST)
    assert (row.title, row.owner_name) == ("Mix of 2027", "DJ Owner")


# --- pauses, restart, the cascade ----------------------------------------------------------------


def test_a_bot_check_pauses_the_run_for_six_hours_and_it_continues_by_itself(setup):
    s = setup
    s.start()
    s.manager.tick()
    s.finish(s.job_of(1), "failed", error="check", failure_kind="bot_check")
    assert s.manager.tick() == 0
    run = s.run()
    assert (run.status, run.reason) == ("paused", "bot_check")
    assert run.paused_until == backcatalog.now_text(NOW + timedelta(hours=PAUSE_HOURS))
    assert jobs.claim_next_queued(s.db, JOB_TYPE) is None, "no download starts against the check"
    s.later(hours=PAUSE_HOURS, minutes=1)
    assert s.manager.tick() >= 1
    assert s.run().status == "running"
    assert s.job_of(1).status == "queued", "the video that hit the check is queued afresh"
    assert s.meta(1)["channel"] == "Artist 1 - Topic", "with the names it had"


def test_a_full_disk_pauses_the_run_until_a_person_continues(setup):
    s = setup
    s.start()
    s.free = 1024**3
    assert s.manager.tick() == 0
    assert (s.run().status, s.run().reason) == ("paused", "disk")
    assert s.run().paused_until is None


def test_a_restart_continues_where_the_run_was(setup):
    s = setup
    s.start()
    s.manager.tick()
    s.finish(s.job_of(1))
    again = s.new_manager()  # a new process: everything comes from the database
    assert again.tick() == 1
    assert [j.external_id for j in s.queued_jobs()] == [vid(2), vid(3), vid(4)]


def test_deleting_the_playlist_takes_the_run_and_its_waiting_jobs_with_it(setup):
    s = setup
    s.start()
    s.manager.tick()
    with s.db.transaction() as conn:
        conn.execute("DELETE FROM playlists")
    assert backcatalog.runs_of(s.db, ("running", "paused")) == []
    assert s.manager.tick() == 0
    assert s.queued_jobs() == [], "the orphan sweep removed the waiting jobs"


def test_the_runs_of_channels_and_programmes_are_untouched_by_the_playlist_side(setup):
    s = setup
    sub, _ = subscriptions.add(s.db, "UC" + "a" * 22, "Blender", 0, "video", False, None)
    channel_run = backcatalog.create_run(
        s.db, sub.id, (backcatalog.Candidate(vid(40), "Channel video", 100),), s.alice.id
    )
    s.start()
    s.manager.tick()
    assert s.job_of(40).backcatalog_run_id == channel_run.id
    assert s.meta(40)["channel"] == "Blender"
