# ruff: noqa: E501
"""Subscribing to a Mediathek programme and polling it (issue #154): `ytp.mediathek_service`,
`ytp.mediathek_core.Queuer` and `ytp.mediathek_poller`. The listing is a fake that answers pages
like the API; no network."""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from tests.helpers.mediathek import fixture_items, make_item, source_error
from tests.helpers.mediathek_world import (
    BASE,
    BERLIN,
    Moments,
    World,
    account,
    episodes,
    meta,
)
from ytp import accounts, backcatalog, jobs, mediathek_subscriptions
from ytp.db import Database
from ytp.direct_jobs import JOB_TYPE, DirectJobMetadata
from ytp.mediathek_core import POLL_PAGES_BIG, MediathekError
from ytp.mediathek_match import Filters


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
    return World(db, moments, episodes(12))


# --- subscribing: only new ----------------------------------------------------------------------


def test_subscribing_for_new_episodes_records_everything_there_as_known_and_queues_nothing(
    world, db
):
    alice = account(db)
    made = world.subscribe(alice)
    assert made.created
    assert made.run is None
    assert made.candidates == 0
    sub = made.subscription
    assert (sub.topic, sub.broadcaster, sub.title) == ("Tatort", "ARD", "Tatort")
    assert sub.last_total == 12
    assert sub.last_checked is not None
    assert world.jobs() == []
    counts = mediathek_subscriptions.counts(db, sub.id)
    assert counts == {"todo": 0, "queued": 0, "skipped": 12, "gone": 0}
    assert accounts.followers(db, "mediathek", sub.id) == [alice.id]


def test_the_first_poll_after_subscribing_finds_nothing_with_one_request(world, db):
    sub = world.subscribe(account(db)).subscription
    world.client.calls.clear()
    assert world.poller.poll(sub) == 0
    assert world.jobs() == []
    assert len(world.client.calls) == 1  # the count did not change: one request


def test_a_poll_never_sees_a_subscription_without_its_baseline(db, moments):
    """The subscription and what was there are one transaction: a poll right after it finds nothing."""
    world = World(db, moments, episodes(60))  # two pages
    sub = world.subscribe(account(db)).subscription
    assert len(mediathek_subscriptions.known_ids(db, sub.id)) == 60
    assert world.poller.due() == []  # just checked, not due


# --- polling: new items -----------------------------------------------------------------------------


def appear(world, *new, total=None):
    world.client.items = list(new) + world.client.items
    world.client.total = total


def test_new_episodes_are_queued_oldest_first_as_series_episodes_for_the_followers(world, db):
    alice, bob = account(db, "alice"), account(db, "bob")
    sub = world.subscribe(alice).subscription
    world.subscribe(bob)  # joins
    appear(
        world,
        make_item(
            "newer0001", "Neuer Fall", published=BASE + 20 * 86400, description="Worum es geht"
        ),
        make_item("older0001", "Älterer Fall", published=BASE + 19 * 86400),
    )
    world.moments.advance(hours=7)
    assert world.poller.poll(sub) == 2
    first, second = world.jobs()
    assert [meta(j).episode_title for j in (first, second)] == ["Älterer Fall", "Neuer Fall"]
    old = meta(first)
    assert (old.source, old.item_id, old.target, old.title) == (
        "mediathekview",
        "older0001",
        "series",
        "Tatort",
    )
    assert (old.season, old.episode) == (
        2026,
        int(datetime.fromtimestamp(BASE + 19 * 86400, BERLIN).strftime("%m%d")),
    )
    assert old.aired == datetime.fromtimestamp(BASE + 19 * 86400, BERLIN).date().isoformat()
    assert old.url.endswith("_1920x1080.mp4")
    assert old.backcatalog is False
    assert meta(second).plot == "Worum es geht"
    assert first.type == JOB_TYPE
    assert first.external_id == "mediathekview:older0001"
    for person in (alice, bob):
        assert accounts.owns_job(db, first.id, person.id)
        assert accounts.owns_job(db, second.id, person.id)
    assert mediathek_subscriptions.counts(db, sub.id)["queued"] == 2
    again = world.poller.poll(sub)
    assert again == 0
    assert len(world.jobs()) == 2


def test_poll_now_wakes_the_direct_worker_when_something_was_queued(world, db):
    sub = world.subscribe(account(db)).subscription
    appear(world, make_item("fresh0001", "Frisch", published=BASE + 30 * 86400))
    assert world.poller.poll_now(sub) == 1
    assert world.worker.woken == 1


def test_known_is_known_in_any_job_state_a_deleted_file_is_not_downloaded_again(world, db):
    """#138: the job row stays when the file is deleted; the poll counts it as known."""
    sub = world.subscribe(account(db)).subscription
    appear(world, make_item("gone00001", "Wird gelöscht", published=BASE + 40 * 86400))
    world.poller.poll(sub)
    (job,) = world.jobs()
    with db.transaction() as conn:
        conn.execute("UPDATE jobs SET status = 'done' WHERE id = ?", (job.id,))
    world.moments.advance(hours=7)
    assert world.poller.poll(sub) == 0
    # the item is no longer listed at all (the owner deleted the file, the Mediathek moved on)
    world.client.items = [i for i in world.client.items if i.api_id != "gone00001"]
    world.client.total = None
    world.moments.advance(hours=7)
    assert world.poller.poll(sub) == 0
    assert len(world.jobs()) == 1


def test_a_failed_download_is_not_retried_by_the_poll(world, db):
    sub = world.subscribe(account(db)).subscription
    appear(world, make_item("fail00001", "Scheitert", published=BASE + 41 * 86400))
    world.poller.poll(sub)
    (job,) = world.jobs()
    with db.transaction() as conn:
        conn.execute("UPDATE jobs SET status = 'failed', error = 'x' WHERE id = ?", (job.id,))
    world.moments.advance(hours=7)
    assert world.poller.poll(sub) == 0
    assert [j.status for j in world.jobs()] == ["failed"]


def test_an_item_that_already_has_a_job_from_the_search_page_is_known_not_downloaded_twice(
    world, db
):
    sub = world.subscribe(account(db)).subscription
    item = make_item("hand00001", "Von Hand", published=BASE + 42 * 86400)
    jobs.submit_job(
        db,
        JOB_TYPE,
        "mediathekview:hand00001",
        json.dumps({"type": "direct"})
        and DirectJobMetadata(
            source="mediathekview",
            item_id="hand00001",
            url=item.url,
            title="Tatort",
            target="series",
            season=1,
            episode=1,
        ).to_json(),
    )
    appear(world, item)
    world.moments.advance(hours=7)
    assert world.poller.poll(sub) == 0
    assert len(world.jobs()) == 1
    assert mediathek_subscriptions.counts(db, sub.id)["queued"] == 1


# --- the filters and the duplicates in a poll -----------------------------------------------------------


def test_versions_trailers_and_clips_are_left_out_with_their_reasons(world, db):
    sub = world.subscribe(account(db)).subscription
    day = BASE + 50 * 86400
    appear(
        world,
        make_item("ok0000001", "Schattenkinder", published=day, duration_s=5293),
        make_item("ad0000001", "Schattenkinder (Audiodeskription)", published=day, duration_s=5293),
        make_item("gs0000001", "Schattenkinder (Gebärdensprache)", published=day, duration_s=5293),
        make_item("tr0000001", "Trailer: Schattenkinder", published=day, duration_s=32),
        make_item("cl0000001", "Ein kurzer Beitrag", published=day, duration_s=300),
    )
    assert world.poller.poll(sub) == 1
    assert [meta(j).item_id for j in world.jobs()] == ["ok0000001"]
    assert mediathek_subscriptions.skipped_by_reason(db, sub.id) == {
        "audio_description": 1,
        "sign_language": 1,
        "extra": 1,
        "short": 1,
    }


def test_the_same_episode_again_with_another_id_is_one_download(world, db):
    sub = world.subscribe(account(db)).subscription
    day = BASE + 60 * 86400
    appear(
        world,
        make_item("rep0000002", "Der Fall", published=day + 86400 * 30, duration_s=5000 + 40),
        make_item("rep0000001", "Der Fall", published=day, duration_s=5000),
    )
    assert world.poller.poll(sub) == 1
    assert mediathek_subscriptions.skipped_by_reason(db, sub.id) == {"duplicate": 1}


def test_filters_changed_later_apply_to_the_next_poll(world, db):
    sub = world.subscribe(account(db)).subscription
    mediathek_subscriptions.update_settings(db, sub.id, {"min_minutes": 90})
    appear(
        world,
        make_item("len0000001", "Ein 80-Minüter", published=BASE + 70 * 86400, duration_s=4800),
    )
    assert world.poller.poll(mediathek_subscriptions.get(db, sub.id)) == 0
    assert mediathek_subscriptions.skipped_by_reason(db, sub.id) == {"short": 1}


# --- the address ---------------------------------------------------------------------------------------------


def test_the_chosen_quality_is_the_address_of_the_job(world, db):
    sub = world.subscribe(account(db), quality="normal").subscription
    appear(world, make_item("q00000001", "Qualität", published=BASE + 80 * 86400))
    world.poller.poll(sub)
    assert meta(world.jobs()[0]).url.endswith("_1280x720.mp4")


def test_an_item_on_a_host_that_is_not_on_the_list_is_skipped_and_no_host_is_added(
    world, db, caplog
):
    sub = world.subscribe(account(db)).subscription
    evil = "https://evil.example/video.mp4"
    appear(
        world,
        make_item(
            "evil00001", "Fremd", published=BASE + 90 * 86400, hd=evil, normal=evil, low=evil
        ),
        make_item(
            "none00001", "Ohne Adresse", published=BASE + 91 * 86400, hd="", normal="", low=""
        ),
    )
    assert world.poller.poll(sub) == 0
    assert world.jobs() == []
    assert mediathek_subscriptions.skipped_by_reason(db, sub.id) == {"host": 1, "no_url": 1}


def test_a_good_address_after_a_refused_one_is_used(world, db):
    sub = world.subscribe(account(db)).subscription
    appear(
        world,
        make_item(
            "mix000001", "Gemischt", published=BASE + 92 * 86400, hd="https://evil.example/a.mp4"
        ),
    )
    assert world.poller.poll(sub) == 1
    assert meta(world.jobs()[0]).url.endswith("_1280x720.mp4")


# --- numbering through the queue -------------------------------------------------------------------------------


def test_two_numberless_episodes_on_one_day_get_two_numbers_that_never_change(world, db):
    sub = world.subscribe(account(db)).subscription
    day = BASE + 100 * 86400
    appear(
        world,
        make_item("day0000002", "Zweiter Fall", published=day + 7200, duration_s=3000),
        make_item("day0000001", "Erster Fall", published=day, duration_s=4000),
    )
    world.poller.poll(sub)
    numbers = {meta(j).episode_title: (meta(j).season, meta(j).episode) for j in world.jobs()}
    first = numbers["Erster Fall"]
    assert numbers["Zweiter Fall"] == (first[0], first[1] + 1)
    # an older episode turning up later does not move them
    appear(world, make_item("late000001", "Spät gefunden", published=BASE + 99 * 86400))
    world.moments.advance(hours=7)
    world.poller.poll(sub)
    again = {meta(j).episode_title: (meta(j).season, meta(j).episode) for j in world.jobs()}
    assert {k: v for k, v in again.items() if k in numbers} == numbers


def test_numbers_the_title_states_are_used_as_they_are(db, moments):
    items = [
        i for i in fixture_items("programme_numbered.json") if i.topic == "In aller Freundschaft"
    ]
    world = World(db, moments, [])
    sub = world.subscribe(
        account(db), topic="In aller Freundschaft", broadcaster="MDR"
    ).subscription
    world.client.items = items
    world.poller.poll(sub)
    numbers = sorted((meta(j).season, meta(j).episode) for j in world.jobs())
    assert numbers == [(26, 16), (26, 17), (26, 18)]  # the audio-description twins were left out


# --- how much of the API a poll reads ----------------------------------------------------------------------------


def test_an_item_that_turns_up_deep_in_the_list_is_found_when_the_count_changes(db, moments):
    world = World(db, moments, episodes(120))
    sub = world.subscribe(account(db)).subscription
    # an old broadcast newly added to the Mediathek sorts deep, not on page 1
    hidden = make_item("deep000001", "Spät eingestellt", published=BASE + 60 * 86400 - 5)
    world.client.items.insert(70, hidden)
    world.client.calls.clear()
    assert world.poller.poll(sub) == 1
    assert [call[2] for call in world.client.calls] == [0, 50, 100]  # page 1 says the count grew
    assert meta(world.jobs()[0]).item_id == "deep000001"
    world.client.calls.clear()
    world.moments.advance(hours=7)
    world.poller.poll(mediathek_subscriptions.get(db, sub.id))
    assert len(world.client.calls) == 1  # and the new count is the one to compare with


def test_a_big_programme_is_only_read_at_its_top(db, moments):
    world = World(db, moments, episodes(1200))  # more than the 1000 hits a look at the start reads
    sub = world.subscribe(account(db)).subscription
    assert sub.floor_ts is not None  # the baseline was cut short: nothing older than it is ever new
    assert len(mediathek_subscriptions.known_ids(db, sub.id)) == 1000
    world.client.calls.clear()
    world.client.total = 1201
    world.poller.poll(sub)
    assert [call[2] for call in world.client.calls] == [0, 50, 100, 150][:POLL_PAGES_BIG]


def test_nothing_older_than_a_cut_baseline_is_new(db, moments):
    world = World(db, moments, episodes(1200))
    sub = world.subscribe(account(db)).subscription
    ancient = make_item("old0000001", "Uralt", published=sub.floor_ts - 86400)
    world.client.items.insert(1100, ancient)  # an old item the baseline never read
    assert world.poller.poll(sub) == 0
    assert world.jobs() == []


# --- errors -----------------------------------------------------------------------------------------------------------


def test_a_failed_look_is_recorded_and_raised_and_the_next_good_one_clears_it(world, db):
    sub = world.subscribe(account(db)).subscription
    world.client.error = source_error("MediathekView did not answer")
    with pytest.raises(MediathekError):
        world.poller.poll(sub)
    sub = mediathek_subscriptions.get(db, sub.id)
    assert sub.last_error == "MediathekView did not answer"
    assert sub.poll_errors == 1
    world.client.error = None
    world.poller.poll(sub)
    sub = mediathek_subscriptions.get(db, sub.id)
    assert sub.last_error is None
    assert sub.poll_errors == 0


def test_one_failing_programme_does_not_stop_the_others_in_a_scheduled_run(db, moments):
    world = World(db, moments, episodes(5) + episodes(5, topic="Polizeiruf 110", channel="ZDF"))
    alice = account(db)
    one = world.subscribe(alice).subscription
    two = world.subscribe(alice, topic="Polizeiruf 110", broadcaster="ZDF").subscription
    appear(
        world,
        make_item(
            "nw00000001", "Neu", published=BASE + 200 * 86400, topic="Polizeiruf 110", channel="ZDF"
        ),
    )
    moments.advance(hours=7)
    real_page = world.client.page

    def page(topic, broadcaster, offset):
        if topic == "Tatort":
            raise source_error("boom")
        return real_page(topic, broadcaster, offset)

    world.client.page = page
    result = world.poller.run_once()
    assert (result.polled, result.failed, result.queued) == (2, 1, 1)
    assert mediathek_subscriptions.get(db, one.id).last_error == "boom"
    assert mediathek_subscriptions.get(db, two.id).last_error is None


# --- the schedule -----------------------------------------------------------------------------------------------------


def test_a_programme_is_due_after_the_interval_and_never_when_paused(world, db):
    alice = account(db)
    sub = world.subscribe(alice).subscription
    paused = world.subscribe(
        alice, topic="Polizeiruf 110", broadcaster="ZDF", poll_minutes=0
    ).subscription
    assert world.poller.due() == []
    world.moments.advance(hours=4)
    assert world.poller.due() == []  # six hours by default (with up to 20 % spread)
    world.moments.advance(hours=4)
    assert [s.id for s in world.poller.due()] == [sub.id]
    assert paused.id not in [s.id for s in world.poller.due()]


def test_a_programme_can_have_its_own_interval(world, db):
    sub = world.subscribe(account(db), poll_minutes=60).subscription
    world.moments.advance(minutes=80)
    assert [s.id for s in world.poller.due()] == [sub.id]


def test_the_scheduled_poll_asks_once_per_due_programme(world, db):
    world.subscribe(account(db))
    world.moments.advance(hours=8)
    world.client.calls.clear()
    world.poller.run_once()
    assert len(world.client.calls) == 1


# --- joining ------------------------------------------------------------------------------------------------------------


def test_subscribing_to_the_same_programme_again_follows_it_and_owns_its_queued_jobs(world, db):
    alice, bob = account(db, "alice"), account(db, "bob")
    sub = world.subscribe(alice).subscription
    appear(world, make_item("jn00000001", "Neu", published=BASE + 300 * 86400))
    world.poller.poll(sub)
    again = world.subscribe(bob)
    assert not again.created
    assert again.subscription.id == sub.id
    assert accounts.followers(db, "mediathek", sub.id) == [alice.id, bob.id]
    (job,) = world.jobs()
    assert accounts.owns_job(db, job.id, bob.id)


def test_any_broadcaster_and_one_broadcaster_are_two_subscriptions(world, db):
    alice = account(db)
    one = world.subscribe(alice, broadcaster="ARD").subscription
    anyone = world.subscribe(alice, broadcaster="").subscription
    assert one.id != anyone.id
    assert (
        world.subscribe(alice, broadcaster="ard").subscription.id == one.id
    )  # case does not matter


def test_a_programme_cannot_be_subscribed_beyond_the_limit(db, moments):
    world = World(db, moments, [])
    alice = account(db)
    for n in range(mediathek_subscriptions.MAX_SUBSCRIPTIONS):
        mediathek_subscriptions.add(db, f"Sendung {n}", "")
    with pytest.raises(mediathek_subscriptions.TooManyMediathekSubscriptions):
        world.subscribe(alice, topic="Eine zu viel", broadcaster="")


# --- the question ---------------------------------------------------------------------------------------------------------


def test_the_question_counts_what_the_filters_take_and_names_the_broadcasters(db, moments):
    items = fixture_items("programme_unnumbered.json")  # Tatort on ARD: twins and trailers
    items += episodes(3, channel="SRF", first=300)
    world = World(db, moments, items)
    found = world.service.preview("Tatort", "ARD")
    assert dict(found.broadcasters) == {"ARD": 8, "SRF": 3}
    assert found.selected == 3  # Schattenkinder, Krank and Risiken mit Nebenwirkungen
    assert found.listed == 11
    assert not found.truncated
    everyone = world.service.preview("Tatort", "")
    assert everyone.selected == 6
    unfiltered = world.service.preview("Tatort", "ARD", Filters(0, False, False, False))
    assert unfiltered.selected == 8 - 3  # the three twins are the same episodes again (duplicates)


def test_the_question_says_when_the_programme_is_bigger_than_what_it_read(db, moments):
    world = World(db, moments, episodes(1100))
    found = world.service.preview("Tatort", "")
    assert found.truncated
    assert found.listed == 1000
    assert found.total == 1100


def test_the_listing_read_for_the_question_is_reused_by_subscribe(world, db):
    world.service.preview("Tatort", "ARD")
    calls = len(world.client.calls)
    world.subscribe(account(db))
    assert len(world.client.calls) == calls


def test_a_failed_listing_makes_no_subscription(world, db):
    world.client.error = source_error("MediathekView did not answer")
    with pytest.raises(MediathekError):
        world.subscribe(account(db))
    assert mediathek_subscriptions.list_all(db) == []


# --- subscribing for everything: the run ----------------------------------------------------------------------------------------


def test_subscribing_for_everything_makes_a_run_and_records_what_it_will_take(world, db):
    sub_made = world.subscribe(account(db), mode="all")
    assert sub_made.candidates == 12
    assert sub_made.run is not None
    assert sub_made.run.total == 12
    counts = mediathek_subscriptions.counts(db, sub_made.subscription.id)
    assert counts["todo"] == 12
    assert world.jobs() == []
    # a poll in between neither queues them nor duplicates them
    appear(world, make_item("allnew0001", "Neu", published=BASE + 400 * 86400))
    assert world.poller.poll(sub_made.subscription) == 1
    assert [meta(j).item_id for j in world.jobs()] == ["allnew0001"]


def test_a_run_skips_the_items_the_filters_leave_out_and_takes_the_rest(db, moments):
    items = fixture_items("programme_unnumbered.json")
    world = World(db, moments, items)
    made = world.subscribe(account(db), mode="all")
    assert made.candidates == 3
    assert made.skipped == {"audio_description": 3, "extra": 2}
    assert backcatalog.get_mediathek_run(db, made.subscription.id).total == 3


def test_the_payload_of_a_run_item_is_what_the_queue_needs(world, db):
    made = world.subscribe(account(db), mode="all")
    (row,) = db.query(
        "SELECT payload FROM backcatalog_videos WHERE run_id = ? AND video_id = 'ep000011x'",
        (made.run.id,),
    )
    assert json.loads(row["payload"])["title"] == "Fall 11"
