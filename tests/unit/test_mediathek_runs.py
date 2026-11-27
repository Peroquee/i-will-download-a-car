# ruff: noqa: E501
"""The throttled "load all" of a Mediathek subscription (issue #154) on the machinery of #137:
`ytp.backcatalog` for both kinds, expiry, and `sweep_orphans`."""

from __future__ import annotations

import pytest

from tests.helpers.mediathek import fixture_items, make_item
from tests.helpers.mediathek_world import (
    BASE,
    Moments,
    World,
    account,
    episodes,
    meta,
)
from ytp import accounts, backcatalog, jobs, mediathek_service, mediathek_subscriptions
from ytp.db import Database
from ytp.mediathek_match import Filters
from ytp.monitor import expected_failure


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "app.db")
    yield database
    database.close()


@pytest.fixture
def moments():
    return Moments()


@pytest.fixture
def world(db, moments):
    return World(db, moments, episodes(8))


def started(world, db, **kw):
    made = world.subscribe(account(db), mode="all", **kw)
    return made.subscription, made.run


def set_status(db, job_id, status, *, kind=None):
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET status = ?, error = ?, failure_kind = ? WHERE id = ?",
            (status, "x" if status == "failed" else None, kind, job_id),
        )


def waiting(db, run):
    return [
        jobs.Job.from_row(r)
        for r in db.query(
            "SELECT * FROM jobs WHERE backcatalog_run_id = ? AND status = 'queued' ORDER BY id",
            (run.id,),
        )
    ]


# --- pacing ---------------------------------------------------------------------------------------


def test_a_run_keeps_three_downloads_waiting_and_adds_the_next_as_they_finish(world, db):
    sub, run = started(world, db)
    assert world.manager.tick() == 3
    assert len(waiting(db, run)) == backcatalog.WAITING_MAX
    assert world.worker.woken == 1
    assert world.manager.tick() == 0  # still three waiting
    for job in waiting(db, run)[:2]:
        set_status(db, job.id, "done")
    assert world.manager.tick() == 2
    assert len(waiting(db, run)) == 3
    assert mediathek_subscriptions.counts(db, sub.id) == {
        "todo": 3,
        "queued": 5,
        "skipped": 0,
        "gone": 0,
    }


def test_the_downloads_of_a_run_are_last_in_line_and_marked(world, db):
    _sub, run = started(world, db)
    world.manager.tick()
    other = jobs.submit_job(
        db, "direct", "mediathekview:hand000001", meta(world.jobs()[0]).to_json()
    )[0]
    # the manual download made AFTER the run's still goes first
    first = jobs.claim_next_queued(db, "direct")
    assert first.id == other.id
    second = jobs.claim_next_queued(db, "direct")
    assert second.backcatalog_run_id == run.id
    assert meta(second).backcatalog is True


def test_the_run_queues_newest_first_with_stable_numbers_and_the_followers_as_owners(world, db):
    sub, _run = started(world, db)
    (alice,) = accounts.followers(db, "mediathek", sub.id)
    world.manager.tick()
    titles = [meta(j).episode_title for j in world.jobs()]
    assert titles == ["Fall 7", "Fall 6", "Fall 5"]
    numbers = {(meta(j).season, meta(j).episode) for j in world.jobs()}
    assert len(numbers) == 3
    assert all(accounts.owns_job(db, j.id, alice) for j in world.jobs())


def test_the_run_is_done_when_everything_is_settled(world, db):
    sub, _run = started(world, db)
    for _ in range(6):
        world.manager.tick()
        for job in world.jobs():
            if job.status == "queued":
                set_status(db, job.id, "done")
    world.manager.tick()
    assert backcatalog.get_mediathek_run(db, sub.id).status == "done"
    assert backcatalog.view(db, backcatalog.get_mediathek_run(db, sub.id))["done"] == 8
    assert len(world.jobs()) == 8


# --- control ------------------------------------------------------------------------------------------


def test_a_paused_run_is_not_claimed_and_continues_when_resumed(world, db):
    sub, run = started(world, db)
    world.manager.tick()
    assert backcatalog.pause(db, run, "manual")
    assert jobs.claim_next_queued(db, "direct") is None
    assert world.manager.tick() == 0
    assert backcatalog.resume(db, backcatalog.get_mediathek_run(db, sub.id))
    assert jobs.claim_next_queued(db, "direct") is not None


def test_cancelling_removes_the_waiting_jobs_and_keeps_the_ones_that_run(world, db):
    _sub, run = started(world, db)
    world.manager.tick()
    running = jobs.claim_next_queued(db, "direct")
    removed = backcatalog.cancel(db, run)
    assert removed == 2
    assert [j.id for j in world.jobs()] == [running.id]
    assert world.manager.tick() == 0


def test_a_full_disk_pauses_the_run(db, moments):
    from collections import namedtuple

    Usage = namedtuple("Usage", "total used free")
    world = World(db, moments, episodes(5))
    world.manager._disk_path = db  # any path-like: the usage function is a stand-in
    world.manager._usage = lambda _p: Usage(100, 99, 1)
    sub, _run = started(world, db)
    assert world.manager.tick() == 0
    paused = backcatalog.get_mediathek_run(db, sub.id)
    assert (paused.status, paused.reason) == ("paused", "disk")


def test_a_second_run_cannot_start_while_one_runs_and_a_later_one_takes_only_what_is_unknown(
    world, db
):
    sub, run = started(world, db)
    with pytest.raises(backcatalog.RunActive):
        mediathek_service.start_run(world.service, sub, 1)
    backcatalog.cancel(db, run)
    world.client.items = [
        make_item("later00001", "Später", published=BASE + 500 * 86400),
        *world.client.items,
    ]
    found = mediathek_service.run_preview(world.service, sub)
    # the cancelled run's items are 'todo' rows (waiting, known), so only the new one is offered
    assert found == {"count": 1, "listed": 9, "known": 8, "skipped": {}}
    fresh = mediathek_service.start_run(world.service, sub, 1)
    assert fresh.total == 1
    assert fresh.id != run.id


def test_load_all_later_judges_what_a_new_only_subscription_skipped_again(world, db):
    """Subscribed for new episodes only, then "load all": the baseline is not 'known' for a run."""
    sub = world.subscribe(account(db)).subscription
    assert mediathek_subscriptions.counts(db, sub.id)["skipped"] == 8
    found = mediathek_service.run_preview(world.service, sub)
    assert (found["count"], found["known"]) == (8, 0)
    run = mediathek_service.start_run(world.service, sub, 1)
    assert run.total == 8
    counts = mediathek_subscriptions.counts(db, sub.id)
    assert (counts["todo"], counts["skipped"]) == (8, 0)


def test_load_all_later_takes_the_versions_back_when_the_filter_was_switched_off(db, moments):
    world = World(db, moments, fixture_items("programme_unnumbered.json"))
    sub = world.subscribe(account(db)).subscription
    mediathek_subscriptions.update_settings(
        db, sub.id, {"skip_audio_description": False, "skip_extras": False, "min_minutes": 0}
    )
    sub = mediathek_subscriptions.get(db, sub.id)
    assert sub.filters == Filters(0, False, True, False)
    found = mediathek_service.run_preview(world.service, sub)
    assert found["count"] == 5  # three episodes (the twins are duplicates) and two trailers
    assert found["skipped"] == {"duplicate": 3}


# --- expiry -----------------------------------------------------------------------------------------------


def test_an_episode_that_is_not_there_any_more_is_gone_not_retried_and_not_an_alert(world, db):
    sub, _run = started(world, db)
    world.manager.tick()
    victim = world.jobs()[0]
    set_status(db, victim.id, "failed", kind="gone")
    world.manager.tick()
    api_id = meta(victim).item_id
    row = db.query(
        "SELECT state, reason FROM mediathek_episodes WHERE subscription_id = ? AND api_id = ?",
        (sub.id, api_id),
    )[0]
    assert (row["state"], row["reason"]) == ("gone", "gone")
    assert mediathek_subscriptions.counts(db, sub.id)["gone"] == 1
    assert [j.status for j in world.jobs() if j.id == victim.id] == ["failed"]  # never queued again
    assert expected_failure(jobs.get_job(db, victim.id))  # no alert, no push message


def test_a_poll_notes_a_depublished_episode_the_run_did_not_notice(world, db):
    sub = world.subscribe(account(db)).subscription
    world.client.items.insert(
        0, make_item("vanish0001", "Verschwindet", published=BASE + 600 * 86400)
    )
    world.poller.poll(sub)
    (job,) = world.jobs()
    set_status(db, job.id, "failed", kind="gone")
    world.moments.advance(hours=7)
    world.poller.poll(mediathek_subscriptions.get(db, sub.id))
    assert mediathek_subscriptions.counts(db, sub.id)["gone"] == 1
    # finished by hand later: the episode counts again
    set_status(db, job.id, "done")
    world.poller.poll(mediathek_subscriptions.get(db, sub.id))
    assert mediathek_subscriptions.counts(db, sub.id)["gone"] == 0


def test_a_download_lost_to_the_network_is_queued_again_with_the_same_numbers_up_to_three_times(
    world, db
):
    sub, run = started(world, db)
    world.manager.tick()
    victim = world.jobs()[0]
    item_id = meta(victim).item_id
    numbers = (meta(victim).season, meta(victim).episode)

    def jobs_of_victim():
        return [j for j in world.jobs() if meta(j).item_id == item_id]

    def lose():
        set_status(db, jobs_of_victim()[0].id, "failed", kind="network")
        world.manager.tick()

    lose()  # first loss: the failed job is deleted and the item queued afresh
    (again,) = jobs_of_victim()
    assert (meta(again).season, meta(again).episode) == numbers
    assert again.status == "queued"
    lose()  # second loss in a row: queued once more after the pause, which is 6 hours
    assert jobs_of_victim() == []
    assert backcatalog.get_mediathek_run(db, sub.id).reason == "network"
    backcatalog.resume(db, backcatalog.get_mediathek_run(db, sub.id))
    world.manager.tick()
    (third,) = jobs_of_victim()
    assert (meta(third).season, meta(third).episode) == numbers
    lose()  # the third loss: the item counts as failed, no fourth try
    state = db.query(
        "SELECT state FROM backcatalog_videos WHERE run_id = ? AND video_id = ?", (run.id, item_id)
    )[0]["state"]
    assert state == "settled"
    assert [j.status for j in jobs_of_victim()] == ["failed"]


def test_two_network_failures_in_a_row_pause_the_run_for_six_hours_then_it_goes_on(
    world, db, moments
):
    sub, run = started(world, db)
    world.manager.tick()
    for job in waiting(db, run)[:2]:
        set_status(db, job.id, "failed", kind="network")
    world.manager.tick()
    paused = backcatalog.get_mediathek_run(db, sub.id)
    assert (paused.status, paused.reason) == ("paused", "network")
    moments.advance(hours=7)
    world.manager.tick()
    assert backcatalog.get_mediathek_run(db, sub.id).status == "running"


# --- sweep_orphans: never a live run's job, YouTube or Mediathek ---------------------------------------------------


def youtube_run(db):
    from ytp import subscriptions

    sub, _ = subscriptions.add(db, "UC" + "a" * 22, "Kanal")
    candidates = (backcatalog.Candidate("v" * 11, "Video", 100),)
    return sub, backcatalog.create_run(db, sub.id, candidates, None)


def queued_job(db, external_id, run_id, job_type="youtube"):
    job, _ = jobs.submit_job(db, job_type, external_id, '{"type": "x"}', backcatalog_run_id=run_id)
    return job


def test_sweep_never_deletes_a_job_of_a_live_run_of_either_kind(world, db):
    _sub, mrun = started(world, db)
    _ysub, yrun = youtube_run(db)
    mine = queued_job(db, "mediathekview:live000001", mrun.id, "direct")
    theirs = queued_job(db, "yt-live-1", yrun.id)
    assert backcatalog.sweep_orphans(db) == 0
    assert backcatalog.pause(db, mrun, "manual")
    assert backcatalog.pause(db, yrun, "manual")
    assert backcatalog.sweep_orphans(db) == 0  # a paused run is a live run
    assert jobs.get_job(db, mine.id) is not None
    assert jobs.get_job(db, theirs.id) is not None


def test_sweep_deletes_the_waiting_jobs_of_runs_that_no_longer_exist_only(world, db):
    _sub, mrun = started(world, db)
    _ysub, yrun = youtube_run(db)
    live_m = queued_job(db, "mediathekview:live000002", mrun.id, "direct")
    live_y = queued_job(db, "yt-live-2", yrun.id)
    dead_m = queued_job(db, "mediathekview:dead000001", 9990, "direct")
    dead_y = queued_job(db, "yt-dead-1", 9991)
    started_dead = queued_job(db, "yt-dead-2", 9992)
    set_status(db, started_dead.id, "downloading")
    plain = queued_job(db, "yt-plain-1", None)
    assert backcatalog.sweep_orphans(db) == 2
    assert jobs.get_job(db, dead_m.id) is None
    assert jobs.get_job(db, dead_y.id) is None
    for keep in (live_m, live_y, started_dead, plain):
        assert jobs.get_job(db, keep.id) is not None


def test_removing_a_subscription_takes_its_run_along_and_the_sweep_takes_its_waiting_jobs(
    world, db
):
    sub, run = started(world, db)
    world.manager.tick()
    assert len(waiting(db, run)) == 3
    mediathek_subscriptions.delete(db, sub.id)
    assert backcatalog.get_mediathek_run(db, sub.id) is None
    assert db.query("SELECT 1 FROM backcatalog_videos WHERE run_id = ?", (run.id,)) == []
    assert world.manager.tick() == 0  # the sweep runs at the start of a tick
    assert waiting(db, run) == []


def test_a_run_whose_subscription_is_going_away_does_nothing(world, db):
    _sub, _run = started(world, db)
    world.manager._mediathek = type(
        "Gone", (), {"get": lambda self, i: None, "wake": lambda self: None}
    )()
    assert world.manager.tick() == 0


# --- a run item that cannot be queued ---------------------------------------------------------------------------------


def test_a_run_item_with_no_usable_address_is_settled_not_stuck(db, moments):
    gone = make_item("bad0000001", "Ohne Adresse", hd="", normal="", low="", published=BASE)
    world = World(db, moments, [gone])
    sub, _run = started(world, db)
    world.manager.tick()
    assert world.jobs() == []
    assert backcatalog.get_mediathek_run(db, sub.id).status == "done"


def test_a_run_item_with_an_unreadable_payload_is_settled_not_stuck(world, db):
    sub, _run = started(world, db)
    with db.transaction() as conn:
        conn.execute("UPDATE backcatalog_videos SET payload = 'nonsense'")
    world.manager.tick()
    assert world.jobs() == []
    assert backcatalog.get_mediathek_run(db, sub.id).status == "done"
