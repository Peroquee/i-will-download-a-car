"""Push messages for finished and failed downloads (issue #153): `ytp.notifier`."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from tests.helpers.fake_alert_target import FakeAlertTarget
from ytp import jobs
from ytp.alerts import Alerter
from ytp.db import Database, get_state, set_state
from ytp.notifier import (
    DEFAULT_EVENTS,
    MAX_TITLES,
    MAX_WAIT_SECONDS,
    QUIET_SECONDS,
    TEST_PAUSE_SECONDS,
    JobNotifier,
)
from ytp.state_keys import NOTIFY_CURSOR, NOTIFY_EVENTS

START = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


class Moments:
    """The wall clock (a datetime) and the monotonic one (a float), moved together by hand."""

    def __init__(self) -> None:
        self.now = START
        self.mono = 1000.0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)
        self.mono += seconds


class Sender:
    """What the notifier needs of an `Alerter`: records instead of sending."""

    host = "ntfy"

    def __init__(self) -> None:
        self.sent = []
        self.test_answer: str | None = None

    def notify(self, alert) -> None:
        self.sent.append(alert)

    def send_now(self, alert) -> str | None:
        self.sent.append(alert)
        return self.test_answer


@pytest.fixture
def db(tmp_path) -> Database:
    database = Database.open(tmp_path / "app.db")
    yield database
    database.close()


@pytest.fixture
def clock() -> Moments:
    return Moments()


@pytest.fixture
def sender() -> Sender:
    return Sender()


def make(db, clock, sender, **kw) -> JobNotifier:
    kw.setdefault("link_base", "http://192.168.178.50:8088")
    return JobNotifier(db, sender, now=clock, monotonic=lambda: clock.mono, **kw)


def stamp(clock: Moments, seconds_ago: float = 0.0) -> str:
    when = clock.now - timedelta(seconds=seconds_ago)
    return when.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def finish(
    db,
    clock,
    title,
    *,
    status="done",
    error=None,
    ago=0.0,
    channel="Chan",
    failure_kind=None,
    backcatalog_run_id=None,
):
    """A YouTube job that reached `status` `ago` seconds before the fake now."""
    video = "vid-" + title[:30]
    meta = json.dumps({"type": "youtube", "video_id": video, "channel": channel, "title": title})
    job, _ = jobs.submit_job(db, "youtube", video, meta)
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET status = ?, error = ?, updated_at = ?, failure_kind = ?, "
            "backcatalog_run_id = ? WHERE id = ?",
            (status, error, stamp(clock, ago), failure_kind, backcatalog_run_id, job.id),
        )
    return job


def armed(db, clock, sender, **kw) -> JobNotifier:
    """A notifier that has done its first look (which only sets the cursor to "now")."""
    notifier = make(db, clock, sender, **kw)
    notifier.run_once()
    assert get_state(db, NOTIFY_CURSOR)
    clock.advance(60)  # so that `finish(..., ago=N)` with N < 60 lies after the cursor
    return notifier


# --- when it is on ------------------------------------------------------------------------


def test_without_a_sender_nothing_is_sent_and_no_cursor_is_kept(db, clock):
    notifier = JobNotifier(db, None, now=clock)
    finish(db, clock, "A")
    notifier.run_once()
    assert not notifier.configured
    assert notifier.host is None
    assert not get_state(db, NOTIFY_CURSOR)


def test_the_first_look_does_not_announce_old_jobs(db, clock, sender):
    finish(db, clock, "Old", ago=3600)
    notifier = make(db, clock, sender)
    notifier.run_once()
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert sender.sent == []


def test_switching_it_on_later_does_not_announce_what_finished_while_it_was_off(db, clock, sender):
    notifier = armed(db, clock, sender)
    notifier.set_events("off")
    notifier.run_once()
    assert not get_state(db, NOTIFY_CURSOR)  # cleared while off
    finish(db, clock, "WhileOff")
    clock.advance(3600)
    notifier.run_once()
    notifier.set_events("both")
    notifier.run_once()  # the first look after switching on: the cursor starts now
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert sender.sent == []
    finish(db, clock, "After", ago=0)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert len(sender.sent) == 1
    assert "After" in sender.sent[0].message


def test_events_default_to_both_and_only_known_values_are_stored(db, clock, sender):
    notifier = make(db, clock, sender)
    assert notifier.events() == DEFAULT_EVENTS == "both"
    notifier.set_events("failed")
    assert notifier.events() == "failed"
    with pytest.raises(ValueError, match="events must be one of"):
        notifier.set_events("everything")
    set_state(db, NOTIFY_EVENTS, "garbage")  # edited by hand
    assert notifier.events() == "both"


# --- what is announced ----------------------------------------------------------------------


def test_a_finished_download_is_announced_after_the_quiet_time(db, clock, sender):
    notifier = armed(db, clock, sender)
    finish(db, clock, "Great Video", channel="Some Channel")
    notifier.run_once()
    assert sender.sent == []  # still inside the window: more may come
    clock.advance(QUIET_SECONDS - 1)
    notifier.run_once()
    assert sender.sent == []
    clock.advance(2)
    notifier.run_once()
    (alert,) = sender.sent
    assert alert.title == "1 Download fertig"
    assert alert.message == "- Some Channel - Great Video"
    assert alert.priority == "default"
    assert alert.click == "http://192.168.178.50:8088/dashboard"
    notifier.run_once()
    assert len(sender.sent) == 1  # once


def test_a_failed_download_names_the_reason_and_has_high_priority(db, clock, sender):
    notifier = armed(db, clock, sender)
    finish(db, clock, "Broken", status="failed", error="no space left on device")
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    (alert,) = sender.sent
    assert alert.title == "1 Download fehlgeschlagen"
    assert alert.message == "- Chan - Broken: no space left on device"
    assert alert.priority == "high"  # not "urgent": no break through do-not-disturb (#153)
    assert alert.urgent is False
    assert alert.tags == "warning"


def test_a_failure_without_a_reason_still_gets_a_line(db, clock, sender):
    notifier = armed(db, clock, sender)
    finish(db, clock, "Odd", status="failed", error=None)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert "kein Grund gespeichert" in sender.sent[0].message


def test_many_finishes_in_a_window_are_one_message_with_a_cut_list(db, clock, sender):
    notifier = armed(db, clock, sender)
    for index in range(30):
        finish(db, clock, f"Video {index:02d}", ago=30 - index)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    (alert,) = sender.sent
    assert alert.title == "30 Downloads fertig"
    lines = alert.message.splitlines()
    assert len(lines) == MAX_TITLES + 1
    assert lines[-1] == f"... und {30 - MAX_TITLES} weitere"


def test_done_and_failed_in_one_window_are_one_message_failures_first(db, clock, sender):
    notifier = armed(db, clock, sender)
    finish(db, clock, "Good One", ago=50)
    finish(db, clock, "Good Two", ago=40)
    finish(db, clock, "Bad One", status="failed", error="HTTP 403", ago=30)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    (alert,) = sender.sent
    assert alert.title == "2 fertig, 1 fehlgeschlagen"
    assert alert.message.splitlines() == [
        "Fehlgeschlagen:",
        "- Chan - Bad One: HTTP 403",
        "Fertig:",
        "- Chan - Good One",
        "- Chan - Good Two",
    ]
    assert alert.priority == "high"


def test_a_steady_stream_is_cut_into_one_message_per_ten_minutes(db, clock, sender):
    """A back catalogue that finishes a video every minute for an hour never gives 60 messages."""
    notifier = armed(db, clock, sender)
    for minute in range(61):
        finish(db, clock, f"Video {minute:02d}")
        notifier.run_once()
        clock.advance(60)
    notifier.run_once()
    assert 4 <= len(sender.sent) <= 7  # about one per MAX_WAIT_SECONDS
    assert MAX_WAIT_SECONDS == 600
    counts = [int(alert.title.split()[0]) for alert in sender.sent]
    assert sum(counts) >= 50  # nothing is lost, only bundled


def test_the_event_setting_chooses_what_is_announced_but_the_cursor_still_moves(db, clock, sender):
    notifier = armed(db, clock, sender)
    notifier.set_events("failed")
    finish(db, clock, "Fine", ago=30)
    finish(db, clock, "Bad", status="failed", error="x", ago=20)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert [a.title for a in sender.sent] == ["1 Download fehlgeschlagen"]
    notifier.set_events("done")  # the earlier failure must not come back
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert len(sender.sent) == 1


def test_only_done_does_not_announce_failures(db, clock, sender):
    notifier = armed(db, clock, sender)
    notifier.set_events("done")
    finish(db, clock, "Bad", status="failed", error="x", ago=30)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert sender.sent == []


def test_expected_failures_stay_in_the_app(db, clock, sender):
    """The same rule as the alert log: members-only videos and back-catalogue casualties."""
    notifier = armed(db, clock, sender)
    finish(db, clock, "Members", status="failed", error="x", failure_kind="members", ago=40)
    finish(
        db,
        clock,
        "Private",
        status="failed",
        error="x",
        failure_kind="private",
        backcatalog_run_id=4,
        ago=30,
    )
    finish(db, clock, "Real", status="failed", error="disk full", ago=20)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    (alert,) = sender.sent
    assert "Members" not in alert.message
    assert "Private" not in alert.message
    assert "Real" in alert.message
    assert alert.title == "1 Download fehlgeschlagen"


def test_a_job_that_is_downloaded_again_and_finishes_again_is_announced_again(db, clock, sender):
    notifier = armed(db, clock, sender)
    job = finish(db, clock, "Again", ago=30)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    clock.advance(60)
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'done', updated_at = ? WHERE id = ?", (stamp(clock), job.id)
        )
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert len(sender.sent) == 2


def test_a_restart_inside_the_window_loses_nothing(db, clock, sender):
    notifier = armed(db, clock, sender)
    finish(db, clock, "Pending")
    clock.advance(30)
    notifier.run_once()
    assert sender.sent == []
    again = make(db, clock, sender)  # the app restarted: a new object, the same database
    clock.advance(QUIET_SECONDS)
    again.run_once()
    assert len(sender.sent) == 1
    assert "Pending" in sender.sent[0].message


def test_an_unreadable_cursor_starts_again_from_now_instead_of_announcing_everything(
    db, clock, sender
):
    notifier = armed(db, clock, sender)
    finish(db, clock, "Old", ago=3000)
    set_state(db, NOTIFY_CURSOR, "garbage|x")
    notifier.run_once()
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert sender.sent == []


# --- the text -------------------------------------------------------------------------------


def test_english_texts(db, clock, sender):
    notifier = armed(db, clock, sender, language="en")
    finish(db, clock, "A", ago=20)
    finish(db, clock, "B", status="failed", error="boom", ago=10)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    (alert,) = sender.sent
    assert alert.title == "1 finished, 1 failed"
    assert alert.message.splitlines()[0] == "Failed:"


def test_a_title_is_ascii_for_the_http_header_and_cleaned_in_the_body(db, clock, sender):
    notifier = armed(db, clock, sender)
    finish(db, clock, "Über\nuns\t192.168.1.20 " + "x" * 200, ago=10)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    (alert,) = sender.sent
    assert alert.title.isascii()
    assert "\n" not in alert.message.removeprefix("- ")
    assert "192.168.1.20" not in alert.message  # addresses are redacted like in the alert log
    assert len(alert.message) < 120
    assert alert.message.endswith("...")


def test_no_link_without_a_link_base(db, clock, sender):
    notifier = armed(db, clock, sender, link_base="")
    finish(db, clock, "A", ago=10)
    clock.advance(QUIET_SECONDS + 1)
    notifier.run_once()
    assert sender.sent[0].click == ""


# --- the test button ------------------------------------------------------------------------


def test_the_test_message_goes_out_at_once_and_is_rate_limited(db, clock, sender):
    notifier = make(db, clock, sender)
    assert notifier.test_wait() == 0
    assert notifier.send_test() is None
    assert sender.sent[0].kind == "test"
    assert sender.sent[0].title == "Test-Mitteilung"
    assert 0 < notifier.test_wait() <= TEST_PAUSE_SECONDS
    clock.advance(TEST_PAUSE_SECONDS + 1)
    assert notifier.test_wait() == 0


def test_a_failing_server_is_reported_by_name(db, clock, sender):
    sender.test_answer = "HTTP 403"
    assert make(db, clock, sender).send_test() == "HTTP 403"


def test_the_test_needs_a_sender(db, clock):
    assert JobNotifier(db, None, now=clock).send_test() == "not configured"


# --- failures and secrets ---------------------------------------------------------------------


def test_a_sender_that_raises_never_breaks_the_look(db, clock, sender, caplog):
    notifier = armed(db, clock, sender)

    def boom(_alert):
        raise RuntimeError("boom")

    sender.notify = boom
    finish(db, clock, "A", ago=10)
    clock.advance(QUIET_SECONDS + 1)
    with caplog.at_level(logging.ERROR):
        notifier.run_once()  # no exception
    assert "looking for jobs to announce failed" in caplog.text


@pytest.mark.security
def test_neither_the_address_nor_the_token_reach_the_log_or_the_notifier(db, clock, caplog):
    """The real sender against a fake server: a good run, a failing run and the test button."""
    target = FakeAlertTarget().start()
    try:
        url = target.url  # http://127.0.0.1:<port>/vpn-alerts-secret-topic
        alerter = Alerter(url, "bearer-secret-value", retry_pauses=(), timeout=1.0)
        notifier = armed(db, clock, alerter)
        with caplog.at_level(logging.DEBUG):
            finish(db, clock, "Fine", ago=10)
            clock.advance(QUIET_SECONDS + 1)
            notifier.run_once()
            assert target.wait_for(1)
            target.status = 403
            assert notifier.send_test() == "HTTP 403"
            finish(db, clock, "Bad", status="failed", error="x", ago=5)
            clock.advance(QUIET_SECONDS + 1)
            notifier.run_once()
            alerter.close(3)
        everything = caplog.text + " ".join(str(r.__dict__) for r in caplog.records)
        for secret in ("vpn-alerts-secret-topic", "bearer-secret-value"):
            assert secret not in everything
            assert secret not in repr(alerter)
        headers = target.received[0]["headers"]
        assert headers["authorization"] == "Bearer bearer-secret-value"
        assert headers["click"] == "http://192.168.178.50:8088/dashboard"
        assert headers["priority"] == "default"
    finally:
        target.stop()
