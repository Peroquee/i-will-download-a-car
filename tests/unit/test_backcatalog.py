# ruff: noqa: E501
"""Loading a channel's whole back catalogue, throttled (issue #137): the listing, the preview, the
pacing, the order in the queue, the speed limit, the pauses, cancel, restart and the disk guard."""

from __future__ import annotations

import dataclasses
import sqlite3
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tests.helpers.clock import DatetimeClock
from tests.helpers.feedxml import CID
from tests.unit.test_youtube_download import World, fake_download
from ytp import accounts, backcatalog, jobs, skipped_videos, subscriptions
from ytp import db as dbmod
from ytp.backcatalog import (
    DISK_FREE_BYTES,
    MAX_ATTEMPTS,
    PAUSE_HOURS,
    WAITING_MAX,
    Backcatalog,
    BackcatalogManager,
    Candidate,
    RunActive,
)
from ytp.channel_videos import CatalogueEntry, ChannelLister
from ytp.config import MIN_RATE_LIMIT, ConfigError, Settings, parse_rate_limit
from ytp.db import Database
from ytp.jobs_api import summarize
from ytp.video_filter import VideoTraits
from ytp.youtube import ProbeError
from ytp.youtube_download import download_options
from ytp.youtube_jobs import JOB_TYPE, YoutubeJobMetadata, job_external_id

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)


def vid(n: int) -> str:
    return f"vid{n:08d}"  # 11 characters


def entry(n: int, duration: int = 600, **traits) -> CatalogueEntry:
    return CatalogueEntry(vid(n), f"Video {n}", duration, VideoTraits(duration=duration, **traits))


class FakeLister:
    """The `list_catalogue` of a ChannelLister: the entries, or an error."""

    def __init__(self, entries=()):
        self.entries = list(entries)
        self.error: ProbeError | None = None
        self.asked: list[str] = []

    def list_catalogue(self, channel_id, limit=5000):
        self.asked.append(channel_id)
        if self.error is not None:
            raise self.error
        return list(self.entries)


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
    def __init__(self, db, entries=(), **sub_fields):
        self.db = db
        self.clock = DatetimeClock(NOW)
        self.worker = FakeWorker()
        self.lister = FakeLister(entries)
        self.free = 100 * 1024**3
        self.sub, _ = subscriptions.add(db, CID, "Blender", **sub_fields)
        self.alice = accounts.create_with_hash(db, "alice", "x", "user")
        accounts.follow(db, "channel", self.sub.id, self.alice.id)
        self.service = Backcatalog(
            db,
            self.lister,
            self.worker,
            clock=self.clock,
            disk_path="/media",
            usage=lambda path: SimpleNamespace(free=self.free),
        )
        self.manager = self.new_manager()

    def later(self, **delta) -> None:
        self.clock.advance(timedelta(**delta))

    def new_manager(self) -> BackcatalogManager:
        return BackcatalogManager(
            self.db,
            subscriptions.get,
            self.worker,
            clock=self.clock,
            disk_path="/media",
            usage=lambda path: SimpleNamespace(free=self.free),
        )

    def start(self):
        return self.service.start(self.sub, self.alice.id)

    def run(self):
        return backcatalog.get_run(self.db, self.sub.id)

    def view(self):
        return backcatalog.view(self.db, self.run())

    def queued_jobs(self):
        return [job for job in jobs.queue_order(self.db) if job.backcatalog_run_id is not None]

    def finish(self, job, status="done", **kw):
        """End a queued job the way a worker would (claimed first when it is only queued)."""
        assert jobs.transition(self.db, job.id, status, expected=("queued", "downloading"), **kw)

    def job_of(self, n: int):
        return jobs.find_job(self.db, JOB_TYPE, vid(n))


@pytest.fixture
def setup(db):
    return Setup(db, [entry(n) for n in range(1, 9)])


# --- the listing ----------------------------------------------------------------------------------------------


def test_the_catalogue_listing_is_not_cut_at_thirty_and_keeps_what_the_filter_needs():
    raw = [
        {
            "id": vid(n),
            "title": f"Video {n}",
            "duration": 90,
            "url": f"https://www.youtube.com/shorts/{vid(n)}",
        }
        if n == 0
        else {"id": vid(n), "title": f"Video {n}", "duration": 600, "live_status": "not_live"}
        for n in range(0, 75)
    ]
    raw += [{"id": vid(3)}, {"id": "short"}, {"title": "no id"}, "junk"]  # a duplicate, odd entries
    seen = {}

    def extract(url, options, limit):
        seen.update(url=url, limit=limit, flat=options["extract_flat"])
        return raw[:limit]

    probe = SimpleNamespace(proxy="", socket_timeout=10)
    lister = ChannelLister(probe, extract=extract)
    found = lister.list_catalogue(CID)
    assert seen["url"] == f"https://www.youtube.com/channel/{CID}/videos"
    assert seen["limit"] == 5000
    assert seen["flat"] == "in_playlist"
    assert len(found) == 75, "all of them, once each, and not the odd entries"
    assert found[1].duration == 600
    assert found[1].title == "Video 1"
    from ytp.video_filter import skip_reason

    assert skip_reason(found[0].traits) == "short"  # the /shorts/ link in the listing
    assert skip_reason(found[1].traits) is None
    assert len(lister.list(CID)) == 30, "the poller's list keeps its limit of 30"


def test_a_bot_check_in_the_listing_is_reported_as_it_is():
    def extract(url, options, limit):
        raise ProbeError("bot_check", "YouTube asks for a check")

    lister = ChannelLister(SimpleNamespace(proxy="", socket_timeout=10), extract=extract)
    with pytest.raises(ProbeError) as error:
        lister.list_catalogue(CID)
    assert error.value.kind == "bot_check"


# --- the preview ------------------------------------------------------------------------------------------------


def test_the_preview_drops_shorts_lives_premieres_and_everything_the_queue_knows(db):
    entries = [
        entry(1), entry(2), entry(3),
        entry(4, media_type="short"),
        entry(5, live_status="was_live"),
        entry(6, live_status="is_upcoming"),
        entry(7),  # a done job
        entry(8),  # a failed job: known, in ANY state
        entry(9, duration=0),  # the listing does not say how long
        entry(10),  # judged by the poller earlier
    ]  # fmt: skip
    s = Setup(db, entries)
    for n, status in ((7, "done"), (8, "failed")):
        job, _ = jobs.submit_job(db, JOB_TYPE, vid(n), "{}", retry_failed=False)
        jobs.transition(
            db, job.id, status, expected=("queued",), error="x" if status == "failed" else None
        )
    skipped_videos.record(db, s.sub.id, vid(10), "short", "old verdict", None)
    found = s.service.preview(s.sub)
    assert [c.video_id for c in found.candidates] == [vid(n) for n in (1, 2, 3, 9)]
    assert found.listed == 10
    assert found.known == 2
    assert found.skipped == {"live": 1, "premiere": 1, "short": 1}
    assert found.estimate_partial is True
    answer = found.as_dict(free_bytes=123)
    assert answer["count"] == 4
    assert answer["free_bytes"] == 123
    assert skipped_videos.skipped_ids(db, s.sub.id) == {vid(10)}, "a preview writes nothing"
    assert s.run() is None


def test_the_estimate_uses_the_resolution_cap_and_marks_unknown_lengths():
    hour = 3600
    size, partial = backcatalog.estimate_bytes([hour, hour], 1080, False)
    assert size == int(2 * hour * 4.5 * 125_000)
    assert partial is False
    small, _ = backcatalog.estimate_bytes([hour], 360, False)
    best, _ = backcatalog.estimate_bytes([hour], 0, False)
    audio, _ = backcatalog.estimate_bytes([hour], 1080, True)
    assert audio < small < size < best
    assert backcatalog.estimate_bytes([hour, 0], 720, False)[1] is True
    assert backcatalog.estimate_bytes([0, 0], 720, False) == (None, True)
    assert backcatalog.estimate_bytes([], 720, False) == (None, False)


def test_start_uses_the_preview_and_notes_the_skipped_videos(db):
    s = Setup(db, [entry(1), entry(2, media_type="short"), entry(3)])
    s.service.preview(s.sub)
    s.lister.entries = [entry(1)]  # the channel changed: start must use the list that was shown
    run = s.start()
    assert run.total == 2
    assert len(s.lister.asked) == 1
    assert skipped_videos.skipped_ids(db, s.sub.id) == {vid(2)}
    # without a fresh preview, start lists again
    s.manager.tick()
    backcatalog.cancel(db, s.run())
    s.later(minutes=11)
    s.service.preview(s.sub)
    s.later(minutes=11)
    s.start()
    assert len(s.lister.asked) == 3


def test_a_listing_error_starts_nothing(db):
    s = Setup(db, [entry(1)])
    s.lister.error = ProbeError("bot_check", "check")
    with pytest.raises(ProbeError):
        s.start()
    assert s.run() is None
    assert jobs.queue_length(db) == 0


# --- pacing -----------------------------------------------------------------------------------------------------


def test_at_most_three_jobs_wait_and_more_come_as_they_finish(setup):
    s = setup
    s.start()
    assert s.manager.tick() == WAITING_MAX
    assert [j.external_id for j in s.queued_jobs()] == [vid(1), vid(2), vid(3)]
    assert s.worker.woken == 1
    assert s.manager.tick() == 0, "three are waiting: nothing more"
    # one is claimed by the worker (it downloads, no longer waiting) -> one more is added
    claimed = jobs.claim_next_queued(s.db, JOB_TYPE)
    assert claimed.external_id == vid(1)
    assert s.manager.tick() == 1
    s.finish(claimed)
    # the done one is settled; the waiting count is 3 again, so nothing is added
    assert s.manager.tick() == 0
    assert s.view() == {
        "status": "running", "reason": None, "paused_until": None, "total": 8,
        "done": 1, "failed": 0, "waiting": 3, "started_at": s.run().created_at,
    }  # fmt: skip


def test_the_jobs_carry_the_channels_options_the_flag_and_the_followers(db):
    s = Setup(db, [entry(1)], target="podcast", audio_only=True, max_height=720)
    s.start()
    s.manager.tick()
    job = s.job_of(1) or jobs.find_job(db, JOB_TYPE, job_external_id(vid(1), "podcast"))
    meta = YoutubeJobMetadata.model_validate(job.metadata)
    assert (meta.target, meta.audio_only, meta.max_height) == ("podcast", True, 720)
    assert meta.backcatalog is True
    assert meta.from_subscription is True
    assert meta.channel == "Blender"
    assert meta.title == "Video 1"
    assert job.backcatalog_run_id == s.run().id
    assert job.priority == 0
    owners = [
        r["account_id"]
        for r in db.query("SELECT account_id FROM job_owners WHERE job_id = ?", (job.id,))
    ]
    assert owners == [s.alice.id]
    assert job.external_id == f"{vid(1)}@podcast"


def test_a_plain_job_does_not_carry_the_flag():
    assert (
        "backcatalog" not in YoutubeJobMetadata(video_id=vid(1), channel="a", title="b").to_json()
    )
    assert (
        '"backcatalog":true'
        in YoutubeJobMetadata(video_id=vid(1), channel="a", title="b", backcatalog=True).to_json()
    )


def test_a_video_queued_meanwhile_is_not_queued_twice(setup):
    s = setup
    s.start()
    jobs.submit_job(s.db, JOB_TYPE, vid(1), "{}", retry_failed=False)  # a person pasted it
    s.manager.tick()
    assert [j.external_id for j in s.queued_jobs()] == [vid(2), vid(3), vid(4)]
    assert jobs.find_job(s.db, JOB_TYPE, vid(1)).backcatalog_run_id is None


def test_the_run_is_done_when_everything_is_settled(db):
    s = Setup(db, [entry(1), entry(2)])
    s.start()
    s.manager.tick()
    for job in s.queued_jobs():
        s.finish(job)
    s.manager.tick()
    assert s.run().status == "done"
    assert s.view()["done"] == 2
    s.manager.tick()  # nothing happens to a finished run
    assert s.run().status == "done"


def test_a_video_that_fails_for_its_own_reasons_is_settled_without_a_pause(db):
    s = Setup(db, [entry(1), entry(2)])
    s.start()
    s.manager.tick()
    s.finish(s.job_of(1), "failed", error="members only", failure_kind="members")
    s.manager.tick()
    assert s.run().status == "running"
    assert s.view()["failed"] == 1
    assert s.job_of(1).status == "failed", "its row stays for the job list"


def test_the_poller_style_submit_never_requeues_a_failed_back_catalogue_job(setup):
    s = setup
    s.start()
    s.manager.tick()
    s.finish(s.job_of(1), "failed", error="members only", failure_kind="members")
    _, outcome = jobs.submit_job(s.db, JOB_TYPE, vid(1), "{}", retry_failed=False)
    assert outcome == "duplicate"


# --- the order in the queue -------------------------------------------------------------------------------------


def test_back_catalogue_jobs_come_after_every_other_job(setup):
    s = setup
    s.start()
    s.manager.tick()  # three back-catalogue jobs wait, queued first
    normal, _ = jobs.submit_job(s.db, JOB_TYPE, "normalvid01", "{}")
    other, _ = jobs.submit_job(s.db, "podcast", "ep1", "{}")
    assert [j.id for j in jobs.queue_order(s.db)][:2] == [normal.id, other.id]
    assert jobs.queue_ranks(s.db)[normal.id] == 1
    assert jobs.claim_next_queued(s.db, JOB_TYPE).id == normal.id
    assert jobs.claim_next_queued(s.db, JOB_TYPE).external_id == vid(1)
    assert [j.id for j in jobs.active_jobs(s.db)][-1] != normal.id


def test_a_job_made_high_priority_by_a_person_still_goes_first(setup):
    s = setup
    s.start()
    s.manager.tick()
    last = s.queued_jobs()[-1]
    assert jobs.set_priority(s.db, last.id, True)
    assert jobs.claim_next_queued(s.db, JOB_TYPE).id == last.id


def test_the_back_catalogue_goes_behind_the_manual_order_of_normal_jobs(setup):
    s = setup
    s.start()
    s.manager.tick()
    a, _ = jobs.submit_job(s.db, JOB_TYPE, "normalvid01", "{}")
    b, _ = jobs.submit_job(s.db, JOB_TYPE, "normalvid02", "{}")
    moved = jobs.move_in_queue(s.db, b.id, 1)
    assert moved is not None
    assert [j.id for j in jobs.queue_order(s.db)][:2] == [b.id, a.id]


# --- the speed limit --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1M", 1024**2), ("500K", 500 * 1024), ("2G", 2 * 1024**3), ("1m", 1024**2),
        (" 3M ", 3 * 1024**2), ("20480", 20480),
        ("10K", MIN_RATE_LIMIT), ("9K", None), ("0", None), ("0M", None), ("", None),
        ("abc", None), ("1.5M", None), ("-1M", None), ("1MB", None), ("1 M", None),
        ("99999999M", None), ("5000", None),
    ],
)  # fmt: skip
def test_the_rate_limit_is_parsed(text, expected):
    assert parse_rate_limit(text) == expected


def test_the_setting_defaults_to_one_megabyte_and_a_bad_value_stops_the_start():
    from tests.helpers.app import ENV

    base = {**ENV, "DATA_ROOT": "/data"}
    assert Settings.from_env(base).backcatalog_rate_limit == 1024**2
    assert (
        Settings.from_env({**base, "BACKCATALOG_RATE_LIMIT": "500K"}).backcatalog_rate_limit
        == 512000
    )
    with pytest.raises(ConfigError, match="BACKCATALOG_RATE_LIMIT"):
        Settings.from_env({**base, "BACKCATALOG_RATE_LIMIT": "fast"})
    with pytest.raises(ConfigError, match="BACKCATALOG_RATE_LIMIT"):
        Settings.from_env({**base, "BACKCATALOG_RATE_LIMIT": "1K"})


def test_the_download_options_have_a_rate_limit_only_when_asked(tmp_path):
    plain = download_options(tmp_path, proxy="", max_height=720, socket_timeout=10)
    limited = download_options(
        tmp_path, proxy="", max_height=720, socket_timeout=10, rate_limit=1024**2
    )
    assert "ratelimit" not in plain
    assert limited["ratelimit"] == 1024**2


def _run_one(world, job_meta, *, run_id=None, settings=None):
    seen: list = []
    worker = world.worker(download=fake_download(seen=seen))
    if settings is not None:
        worker.settings = settings
    jobs.submit_job(world.db, JOB_TYPE, "aqz-KE-bpKQ", job_meta, backcatalog_run_id=run_id)
    assert worker.run_one() is True
    return seen[0][1]


def _meta(**fields) -> str:
    return YoutubeJobMetadata(
        video_id="aqz-KE-bpKQ", channel="Blender", title="T", **fields
    ).to_json()


def _slow(world):
    return dataclasses.replace(world.settings, backcatalog_rate_limit=512000)


def test_only_back_catalogue_downloads_are_limited(tmp_path):
    world = World(tmp_path)
    assert "ratelimit" not in _run_one(world, _meta())


def test_a_back_catalogue_job_is_limited_by_its_metadata_or_by_its_run(tmp_path):
    world = World(tmp_path / "a")
    options = _run_one(world, _meta(backcatalog=True), settings=_slow(world))
    assert options["ratelimit"] == 512000
    world = World(tmp_path / "b")
    assert _run_one(world, _meta(), run_id=7, settings=_slow(world))["ratelimit"] == 512000


def test_a_resubmitted_or_retried_back_catalogue_job_stays_limited(tmp_path):
    """Starting the same video again (the job list's retry keeps the stored data, the input page
    sends fresh data) must not be a way around the limit."""
    world = World(tmp_path)
    meta = YoutubeJobMetadata(
        video_id="aqz-KE-bpKQ", channel="Blender", title="T", backcatalog=True
    ).to_json()
    job, _ = jobs.submit_job(world.db, JOB_TYPE, "aqz-KE-bpKQ", meta, backcatalog_run_id=7)
    jobs.transition(
        world.db, job.id, "failed", expected=("queued",), error="x", failure_kind="network"
    )
    plain = YoutubeJobMetadata(video_id="aqz-KE-bpKQ", channel="Blender", title="T").to_json()
    again, outcome = jobs.submit_job(world.db, JOB_TYPE, "aqz-KE-bpKQ", plain)  # the input page
    assert outcome == "requeued"
    assert again.backcatalog_run_id == 7
    seen: list = []
    worker = world.worker(download=fake_download(seen=seen))
    assert worker.run_one() is True
    assert seen[0][1]["ratelimit"] == world.settings.backcatalog_rate_limit


# --- pauses -----------------------------------------------------------------------------------------------------


def test_a_bot_check_pauses_the_run_for_six_hours_and_it_continues_by_itself(setup):
    s = setup
    s.start()
    s.manager.tick()
    first = s.job_of(1)
    s.finish(first, "failed", error="check", failure_kind="bot_check")
    waiting_before = {j.id for j in s.queued_jobs()}
    assert s.manager.tick() == 0
    run = s.run()
    assert (run.status, run.reason) == ("paused", "bot_check")
    assert run.paused_until == backcatalog.now_text(NOW + timedelta(hours=PAUSE_HOURS))
    assert s.job_of(1) is None, "the failed job is replaced by a fresh one after the pause"
    # the waiting jobs are held back, so no download starts against the check
    assert jobs.claim_next_queued(s.db, JOB_TYPE) is None
    assert {j.id for j in s.queued_jobs()} == waiting_before - {first.id}
    # nothing is tried while it is paused, however often it is looked at
    for _ in range(5):
        s.later(minutes=50)
        assert s.manager.tick() == 0
    assert s.run().status == "paused"
    s.later(minutes=130)  # 6 h 20 min after the check (5 x 50 min + 130 min)
    assert s.manager.tick() >= 1
    assert s.run().status == "running"
    assert s.run().reason is None
    assert s.job_of(1) is not None
    assert s.job_of(1).status == "queued"
    assert jobs.claim_next_queued(s.db, JOB_TYPE) is not None


def test_a_video_that_keeps_hitting_the_check_ends_as_failed(db):
    s = Setup(db, [entry(1)])
    s.start()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        s.manager.tick()
        s.finish(s.job_of(1), "failed", error="check", failure_kind="bot_check")
        s.manager.tick()
        if attempt < MAX_ATTEMPTS:
            assert s.run().status == "paused"
            s.later(hours=PAUSE_HOURS, minutes=1)
    assert s.job_of(1).status == "failed", "after three tries the failed row stays"
    assert s.view()["failed"] == 1


def test_two_network_failures_in_a_row_pause_but_a_finished_download_in_between_does_not(setup):
    s = setup
    s.start()
    s.manager.tick()
    s.finish(s.job_of(1), "failed", error="net", failure_kind="network")
    s.manager.tick()
    assert s.run().status == "running", "one network failure is no reason to stop"
    s.finish(s.job_of(2))  # a download that works
    s.manager.tick()
    assert s.run().fail_streak == 0
    s.finish(s.job_of(3), "failed", error="net", failure_kind="network")
    s.manager.tick()
    assert s.run().status == "running"
    s.finish(s.job_of(4), "failed", error="net", failure_kind="network")
    s.manager.tick()
    run = s.run()
    assert (run.status, run.reason) == ("paused", "network")


def test_a_person_can_pause_and_continue_and_a_paused_run_holds_its_jobs(setup):
    s = setup
    s.start()
    s.manager.tick()
    run = s.run()
    assert backcatalog.pause(s.db, run, "manual") is True
    assert backcatalog.pause(s.db, s.run(), "manual") is False, "already paused"
    assert s.run().paused_until is None
    s.later(days=3)
    assert s.manager.tick() == 0
    assert s.run().status == "paused", "a manual pause never ends by itself"
    assert jobs.claim_next_queued(s.db, JOB_TYPE) is None
    assert backcatalog.resume(s.db, s.run()) is True
    assert jobs.claim_next_queued(s.db, JOB_TYPE).external_id == vid(1)
    assert backcatalog.resume(s.db, s.run()) is False, "it is running"


def test_the_job_of_a_finished_run_that_a_person_retries_is_not_held(setup):
    s = setup
    s.start()
    s.manager.tick()
    for job in s.queued_jobs():
        s.finish(job, "failed", error="members", failure_kind="members")
    backcatalog.cancel(s.db, s.run())
    again, outcome = jobs.submit_job(s.db, JOB_TYPE, vid(1), "{}")
    assert outcome == "requeued"
    assert again.backcatalog_run_id == s.run().id
    assert jobs.claim_next_queued(s.db, JOB_TYPE).id == again.id


# --- the disk ---------------------------------------------------------------------------------------------------


def test_a_full_disk_stops_the_run_until_a_person_continues(setup):
    s = setup
    s.start()
    s.free = DISK_FREE_BYTES - 1
    assert s.manager.tick() == 0
    run = s.run()
    assert (run.status, run.reason, run.paused_until) == ("paused", "disk", None)
    assert jobs.queue_length(s.db) == 0
    s.later(days=2)
    assert s.manager.tick() == 0
    assert s.run().status == "paused"
    # continuing while the disk is still full stops it again at once, with nothing queued
    backcatalog.resume(s.db, s.run())
    assert s.manager.tick() == 0
    assert s.run().reason == "disk"
    s.free = 50 * 1024**3
    backcatalog.resume(s.db, s.run())
    assert s.manager.tick() == WAITING_MAX


# --- cancel -----------------------------------------------------------------------------------------------------


def test_cancel_removes_only_the_waiting_jobs(setup):
    s = setup
    s.start()
    s.manager.tick()
    downloading = jobs.claim_next_queued(s.db, JOB_TYPE)
    s.manager.tick()  # refilled to three waiting
    finished = s.job_of(2)
    s.finish(finished)
    unrelated, _ = jobs.submit_job(s.db, JOB_TYPE, "normalvid01", "{}")
    removed = backcatalog.cancel(s.db, s.run())
    assert removed == 2
    assert s.run().status == "cancelled"
    assert jobs.get_job(s.db, downloading.id).status == "downloading"
    assert jobs.get_job(s.db, finished.id).status == "done"
    assert jobs.get_job(s.db, unrelated.id).status == "queued"
    assert [j.external_id for j in jobs.queue_order(s.db)] == ["normalvid01"]
    assert s.manager.tick() == 0, "a cancelled run queues nothing"
    assert backcatalog.cancel(s.db, s.run()) is None, "cancelling twice does nothing"
    # the videos that were removed can be taken by a later run; the ones that exist cannot
    found = s.service.preview(s.sub)
    assert vid(1) not in {c.video_id for c in found.candidates}
    assert vid(2) not in {c.video_id for c in found.candidates}
    assert vid(3) in {c.video_id for c in found.candidates}
    new_run = s.start()
    assert new_run.id != s.run().id or new_run.total == len(found.candidates)
    assert s.run().status == "running"


def test_there_is_one_run_per_channel(setup):
    s = setup
    first = s.start()
    with pytest.raises(RunActive):
        s.start()
    backcatalog.pause(s.db, first, "manual")
    with pytest.raises(RunActive):
        s.start()
    backcatalog.cancel(s.db, s.run())
    second = s.start()
    assert second.id != first.id
    assert s.db.query("SELECT COUNT(*) AS n FROM backcatalog_runs")[0]["n"] == 1
    assert (
        s.db.query("SELECT COUNT(*) AS n FROM backcatalog_videos WHERE run_id = ?", (first.id,))[0][
            "n"
        ]
        == 0
    )


def test_unsubscribing_removes_the_run_and_its_waiting_jobs(setup):
    s = setup
    s.start()
    s.manager.tick()
    downloading = jobs.claim_next_queued(s.db, JOB_TYPE)
    assert subscriptions.delete(s.db, s.sub.id) is True
    assert s.run() is None
    s.manager.tick()
    assert [j.id for j in jobs.queue_order(s.db)] == []
    assert jobs.get_job(s.db, downloading.id) is not None


# --- restart ----------------------------------------------------------------------------------------------------


def test_a_new_manager_continues_the_run_after_a_restart(setup):
    s = setup
    s.start()
    s.manager.tick()
    claimed = jobs.claim_next_queued(s.db, JOB_TYPE)
    s.finish(claimed)
    again = s.new_manager()  # the app was restarted: only the database is left
    assert jobs.requeue_interrupted(s.db, JOB_TYPE) == 0
    assert again.tick() == 1
    assert s.view()["done"] == 1
    assert s.view()["waiting"] == 3


def test_a_pause_survives_a_restart_and_ends_on_time(setup):
    s = setup
    s.start()
    s.manager.tick()
    s.finish(s.job_of(1), "failed", error="check", failure_kind="bot_check")
    s.manager.tick()
    restarted = s.new_manager()
    s.later(hours=5)
    assert restarted.tick() == 0
    assert s.run().status == "paused"
    s.later(hours=1, minutes=1)
    assert restarted.tick() >= 1
    assert s.run().status == "running"


def test_a_job_that_was_downloading_at_the_restart_is_queued_again_and_stays_in_the_run(setup):
    s = setup
    s.start()
    s.manager.tick()
    claimed = jobs.claim_next_queued(s.db, JOB_TYPE)
    assert jobs.requeue_interrupted(s.db, JOB_TYPE) == 1
    job = jobs.get_job(s.db, claimed.id)
    assert job.status == "queued"
    assert job.backcatalog_run_id == s.run().id
    s.new_manager().tick()
    assert s.view()["waiting"] == 3


# --- the poller never loads the back catalogue ------------------------------------------------------------------


def test_the_job_list_says_so_in_a_plain_flag(setup):
    s = setup
    s.start()
    s.manager.tick()
    normal, _ = jobs.submit_job(s.db, JOB_TYPE, "normalvid01", "{}")
    flags = {j.external_id: summarize(j, {}, {})["backcatalog"] for j in jobs.queue_order(s.db)}
    assert flags[vid(1)] is True
    assert flags["normalvid01"] is False
    assert summarize(normal, {}, {})["backcatalog"] is False


# --- the migration ----------------------------------------------------------------------------------------------


def test_migration_0026_adds_without_touching_existing_data(tmp_path):
    """Run it over a database that has jobs, subscriptions and followers from before: every row
    stays as it was, the new column is empty and the new tables exist."""
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = [m for m in dbmod.load_migrations() if m.version <= 26]
    dbmod.migrate(conn, [m for m in migrations if m.version < 26])
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "INSERT INTO accounts (id, username, password_hash, role) VALUES (5, 'alice', 'x', 'user')"
    )
    conn.execute(
        "INSERT INTO jobs (id, type, external_id, status, priority, note, queue_position, failure_kind) "
        "VALUES (7, 'youtube', 'aqz-KE-bpKQ', 'failed', 1, 'n', 3, 'bot_check')"
    )
    conn.execute(
        "INSERT INTO jobs (id, type, external_id, status) VALUES (8, 'magnet', 'aaaa', 'done')"
    )
    conn.execute("INSERT INTO job_owners (job_id, account_id) VALUES (7, 5)")
    conn.execute("INSERT INTO job_dismissals (job_id, account_id) VALUES (7, 5)")
    conn.execute(
        "INSERT INTO subscriptions (id, channel_id, channel_name) VALUES (3, ?, 'Blender')", (CID,)
    )
    conn.execute("INSERT INTO subscription_followers (subscription_id, account_id) VALUES (3, 5)")
    conn.execute("COMMIT")
    before_jobs = [tuple(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")]
    before_subs = [tuple(r) for r in conn.execute("SELECT * FROM subscriptions")]
    before_sequence = conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name = 'jobs'"
    ).fetchone()[0]

    assert dbmod.migrate(conn, migrations) == ["0026_back_catalogue.sql"]

    after_jobs = [tuple(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id")]
    assert [row[:-1] for row in after_jobs] == before_jobs
    assert [row[-1] for row in after_jobs] == [None, None]
    assert [tuple(r) for r in conn.execute("SELECT * FROM subscriptions")] == before_subs
    assert (
        conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'jobs'").fetchone()[0]
        == before_sequence
    )
    assert conn.execute("SELECT COUNT(*) FROM job_owners").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM job_dismissals").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_runs").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    # one run per channel, and a run goes with its subscription
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO backcatalog_runs (id, subscription_id, total) VALUES (1, 3, 2)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO backcatalog_runs (subscription_id, total) VALUES (3, 1)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE backcatalog_runs SET status = 'weird'")
    conn.execute(
        "INSERT INTO backcatalog_videos (run_id, position, video_id) VALUES (1, 0, 'aqz-KE-bpKQ')"
    )
    conn.execute("DELETE FROM subscriptions WHERE id = 3")
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_runs").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_videos").fetchone()[0] == 0


def test_candidates_are_plain_values():
    assert Candidate("a" * 11, "t", 5).duration == 5
