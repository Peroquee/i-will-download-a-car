"""The subscriptions to YouTube playlists (issue #156, part 4): the rows, the followers, the
baseline, what the poller has seen and the rule that decides "removed from the playlist" (two
complete listings in a row, never an incomplete one). Plain SQLite; nothing touches the network."""

from __future__ import annotations

import pytest

from ytp import accounts, playlist_store, playlist_subs
from ytp.db import Database
from ytp.playlist_subs import ABSENT_AFTER, TooManyPlaylistSubscriptions

PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
OTHER = "PLbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def vid(n: int) -> str:
    return f"vid{n:08d}"


@pytest.fixture
def db(tmp_path):
    database = Database.open(tmp_path / "app.db")
    yield database
    database.close()


@pytest.fixture
def alice(db):
    return accounts.create_with_hash(db, "alice", "x", "user")


@pytest.fixture
def bob(db):
    return accounts.create_with_hash(db, "bob", "x", "user")


def subscribe(db, account, playlist=PL, n=3, **kw):
    return playlist_subs.subscribe(
        db, account.id, playlist, "Mix of 2026", "DJ", [vid(i) for i in range(1, n + 1)], **kw
    )


# --- subscribing -----------------------------------------------------------------------------


def test_subscribing_makes_the_row_a_subscription_with_a_baseline(db, alice):
    sub, created = subscribe(db, alice, target="music", max_height=720, sponsorblock="mark")
    assert created is True
    assert (sub.playlist_id, sub.title, sub.owner_name) == (PL, "Mix of 2026", "DJ")
    assert (sub.target, sub.audio_only, sub.max_height, sub.sponsorblock) == (
        "music", True, 720, "mark",
    )  # fmt: skip
    assert (sub.enabled, sub.last_checked, sub.poll_errors, bool(sub.baseline_at)) == (
        True, None, 0, True,
    )  # fmt: skip
    seen = playlist_subs.videos(db, sub.id)
    assert set(seen) == {vid(1), vid(2), vid(3)}
    assert {v.state for v in seen.values()} == {"baseline"}
    assert accounts.followers(db, "playlist", sub.id) == [alice.id]
    assert playlist_subs.get(db, sub.id) == sub


def test_a_video_subscription_is_not_audio_only(db, alice):
    sub, _ = subscribe(db, alice)
    assert (sub.target, sub.audio_only) == ("video", False)


def test_a_second_subscriber_follows_and_the_settings_stay_the_first_ones(db, alice, bob):
    first, created = subscribe(db, alice, target="music")
    second, again = subscribe(db, bob, target="video", max_height=360)
    assert (created, again) == (True, False)
    assert second.id == first.id
    assert (second.target, second.max_height) == ("music", None)
    assert accounts.followers(db, "playlist", first.id) == [alice.id, bob.id]
    assert len(playlist_subs.videos(db, first.id)) == 3, "the baseline is not taken again"


def test_a_playlist_that_was_only_downloaded_once_becomes_a_subscription_on_the_same_row(db, alice):
    row = playlist_store.remember(db, PL, "Mix of 2026", "DJ")
    sub, created = subscribe(db, alice)
    assert (created, sub.id) == (True, row.id), "one row per playlist id"


def test_the_subscriptions_of_an_account_and_of_everybody(db, alice, bob):
    one, _ = subscribe(db, alice)
    two, _ = subscribe(db, bob, playlist=OTHER)
    assert [s.id for s in playlist_subs.list_for(db, alice.id)] == [one.id]
    assert {s.id for s in playlist_subs.list_all(db)} == {one.id, two.id}
    assert playlist_subs.followed_ref(db, PL, alice.id) == one.id
    assert playlist_subs.followed_ref(db, PL, bob.id) is None
    assert playlist_subs.followed_ref(db, "PLnothing" + "a" * 20, alice.id) is None


def test_there_is_a_limit(db, alice, monkeypatch):
    monkeypatch.setattr(playlist_subs, "MAX_PLAYLIST_SUBSCRIPTIONS", 1)
    subscribe(db, alice)
    with pytest.raises(TooManyPlaylistSubscriptions):
        subscribe(db, alice, playlist=OTHER)
    subscribe(db, alice)  # the one it already follows is no new one


# --- leaving ---------------------------------------------------------------------------------


def test_the_subscription_ends_with_its_last_follower_and_the_row_stays(db, alice, bob):
    sub, _ = subscribe(db, alice)
    subscribe(db, bob)
    assert playlist_subs.unfollow(db, sub.id, alice.id) == "kept"
    assert playlist_subs.get(db, sub.id) is not None
    assert playlist_subs.unfollow(db, sub.id, alice.id) == "none"
    assert playlist_subs.unfollow(db, sub.id, bob.id) == "ended"
    assert playlist_subs.get(db, sub.id) is None
    assert playlist_subs.videos(db, sub.id) == {}, "its memory goes"
    assert playlist_store.get(db, sub.id) is not None, "the playlist row stays: files, runs, ids"


def test_a_finished_run_of_the_whole_playlist_ends_with_the_subscription(db, alice):
    sub, _ = subscribe(db, alice)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO backcatalog_runs (playlist_ref, total, status) VALUES (?, 3, 'cancelled')",
            (sub.id,),
        )
    assert playlist_subs.unfollow(db, sub.id, alice.id) == "ended"
    assert db.query("SELECT * FROM backcatalog_runs") == []
    subscribe(db, alice)
    assert db.query("SELECT * FROM backcatalog_runs") == [], "a new subscription starts clean"


def test_a_run_still_going_is_not_ended_with_the_subscription(db, alice):
    sub, _ = subscribe(db, alice)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO backcatalog_runs (playlist_ref, total, status) VALUES (?, 3, 'running')",
            (sub.id,),
        )
    assert playlist_subs.unfollow(db, sub.id, alice.id) == "ended"
    assert [r["status"] for r in db.query("SELECT status FROM backcatalog_runs")] == ["running"]


def test_subscribing_again_after_the_end_takes_a_new_baseline(db, alice):
    sub, _ = subscribe(db, alice, n=2)
    playlist_subs.unfollow(db, sub.id, alice.id)
    again, created = subscribe(db, alice, n=5)
    assert created is True
    assert len(playlist_subs.videos(db, again.id)) == 5


def test_an_admin_can_end_it_for_everybody(db, alice, bob):
    sub, _ = subscribe(db, alice)
    subscribe(db, bob)
    assert playlist_subs.end(db, sub.id) is True
    assert playlist_subs.get(db, sub.id) is None
    assert accounts.followers(db, "playlist", sub.id) == []
    assert playlist_subs.end(db, sub.id) is False


def test_deleting_the_last_follower_account_ends_the_subscription(db, alice, bob):
    sub, _ = subscribe(db, alice)
    other, _ = subscribe(db, bob, playlist=OTHER)
    accounts.delete(db, alice.id)
    assert playlist_subs.get(db, sub.id) is None
    assert playlist_subs.get(db, other.id) is not None


# --- what the poller has seen ----------------------------------------------------------------


def test_noted_videos_are_never_forgotten_or_overwritten(db, alice):
    sub, _ = subscribe(db, alice, n=1)
    first = [(vid(7), 1, "queued", ""), (vid(8), 2, "skipped", "short")]
    playlist_subs.note_videos(db, sub.id, first)
    playlist_subs.note_videos(db, sub.id, [(vid(7), 5, "skipped", "x"), (vid(1), 9, "queued", "")])
    seen = playlist_subs.videos(db, sub.id)
    assert (seen[vid(7)].state, seen[vid(8)].state, seen[vid(1)].state) == (
        "queued", "skipped", "baseline",
    )  # fmt: skip
    assert playlist_subs.counts(db, sub.id) == {"known": 3, "queued": 1, "skipped": 1, "absent": 0}


def listed(*numbers):
    return {vid(n) for n in numbers}


def test_a_video_is_absent_only_after_two_complete_listings_without_it(db, alice):
    sub, _ = subscribe(db, alice)
    assert ABSENT_AFTER == 2
    assert playlist_subs.settle_absence(db, sub.id, listed(1, 2), True) == 0
    assert playlist_subs.absent_ids(db, sub.id) == set()
    assert playlist_subs.videos(db, sub.id)[vid(3)].misses == 1
    assert playlist_subs.dirty(db) == [], "one miss is no change for Jellyfin"
    assert playlist_subs.settle_absence(db, sub.id, listed(1, 2), True) == 1
    assert playlist_subs.absent_ids(db, sub.id) == {vid(3)}
    assert playlist_subs.dirty(db) == [sub.id]
    assert playlist_subs.counts(db, sub.id)["absent"] == 1


def test_a_hiccup_in_between_resets_the_count(db, alice):
    sub, _ = subscribe(db, alice)
    playlist_subs.settle_absence(db, sub.id, listed(1, 2), True)
    playlist_subs.settle_absence(db, sub.id, listed(1, 2, 3), True)  # it was only a hiccup
    assert playlist_subs.videos(db, sub.id)[vid(3)].misses == 0
    playlist_subs.settle_absence(db, sub.id, listed(1, 2), True)
    assert playlist_subs.absent_ids(db, sub.id) == set(), "one miss again, not two"


def test_an_incomplete_listing_decides_nothing(db, alice):
    sub, _ = subscribe(db, alice)
    for _ in range(5):
        assert playlist_subs.settle_absence(db, sub.id, listed(1), False) == 0
    assert playlist_subs.absent_ids(db, sub.id) == set()
    assert playlist_subs.videos(db, sub.id)[vid(2)].misses == 0
    assert playlist_subs.dirty(db) == []


def test_a_video_that_comes_back_is_present_again_and_jellyfin_is_asked_to_look(db, alice):
    sub, _ = subscribe(db, alice)
    for _ in range(2):
        playlist_subs.settle_absence(db, sub.id, listed(1, 2), True)
    playlist_subs.clear_dirty(db, sub.id)
    assert playlist_subs.dirty(db) == []
    assert playlist_subs.settle_absence(db, sub.id, listed(1, 2, 3), True) == 1
    assert playlist_subs.absent_ids(db, sub.id) == set()
    assert playlist_subs.dirty(db) == [sub.id]


# --- the check -------------------------------------------------------------------------------


def test_a_check_is_recorded_and_a_failed_one_counts(db, alice):
    sub, _ = subscribe(db, alice)
    playlist_subs.record_poll(db, sub.id, "YouTube asks for a check")
    row = playlist_subs.get(db, sub.id)
    assert (row.last_error, row.poll_errors, bool(row.last_checked)) == (
        "YouTube asks for a check", 1, True,
    )  # fmt: skip
    playlist_subs.record_poll(db, sub.id, "again")
    assert playlist_subs.get(db, sub.id).poll_errors == 2
    playlist_subs.record_poll(db, sub.id, None)
    row = playlist_subs.get(db, sub.id)
    assert (row.last_error, row.poll_errors) == (None, 0)
    playlist_subs.record_poll(db, sub.id, "x" * 900)
    assert len(playlist_subs.get(db, sub.id).last_error) == playlist_subs.MAX_ERROR_LENGTH


def test_a_playlist_that_was_renamed_gets_its_new_title_and_never_an_empty_one(db, alice):
    sub, _ = subscribe(db, alice)
    playlist_subs.set_title(db, sub.id, "Mix of 2027", "")
    row = playlist_subs.get(db, sub.id)
    assert (row.title, row.owner_name) == ("Mix of 2027", "DJ")
    playlist_subs.set_title(db, sub.id, "  ", "X")
    assert playlist_subs.get(db, sub.id).title == "Mix of 2027"
