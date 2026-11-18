"""Starting and stopping the app takes a moment, not five seconds (#143).

Since the graceful shutdown of #117 the app joins its worker threads, and a worker that is idle
sits in a wait of five seconds that only `wake()` ends. A test that replaced `app.state.*_worker`
with a double (many do) left the REAL worker asleep: 128 tests waited 5.1 s each, and the unit job
took twice as long. Shutdown now wakes the worker a thread runs, not the attribute that may point
elsewhere, and these tests fail for any thread of the app that is not told to stop."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from tests.helpers.app import make_client

pytestmark = pytest.mark.unit

LIMIT_SECONDS = 1.0  # a real stop takes about 10 ms; the old wait was 5 s


def stopped_in(client) -> float:
    started = time.monotonic()
    client.__exit__(None, None, None)
    return time.monotonic() - started


def double():
    """What the page and API tests put in place of a worker: no stop_all, a `wake` that does
    nothing."""
    return SimpleNamespace(wake=lambda: None, progress={}, details={})


def test_the_app_with_its_workers_stops_at_once(tmp_path):
    client = make_client(tmp_path)
    client.__enter__()
    assert stopped_in(client) < LIMIT_SECONDS


@pytest.mark.parametrize("role", ["youtube_worker", "podcast_worker", "direct_worker"])
def test_a_worker_replaced_by_a_double_does_not_make_the_stop_wait(tmp_path, role):
    client = make_client(tmp_path)
    client.__enter__()
    assert getattr(client.app.state, role) is not None, "the worker really runs"
    setattr(client.app.state, role, double())
    assert stopped_in(client) < LIMIT_SECONDS


@pytest.mark.parametrize("role", ["youtube_worker", "podcast_worker", "direct_worker"])
def test_a_worker_whose_wake_was_replaced_is_still_stopped_at_once(tmp_path, role):
    """Tests count the wake-ups by putting their own `wake` on the real worker: the stop must not
    depend on it (test_search_download_api did exactly that and waited 5 s in every test)."""
    client = make_client(tmp_path)
    client.__enter__()
    getattr(client.app.state, role).wake = lambda: None
    assert stopped_in(client) < LIMIT_SECONDS


def test_all_three_workers_replaced_do_not_make_the_stop_wait(tmp_path):
    client = make_client(tmp_path)
    client.__enter__()
    for role in ("youtube_worker", "podcast_worker", "direct_worker"):
        setattr(client.app.state, role, double())
    assert stopped_in(client) < LIMIT_SECONDS


def test_every_thread_the_app_starts_ends_with_it(tmp_path):
    """A new loop that is not told to stop fails here, whatever it is called."""
    before = set(threading.enumerate())
    client = make_client(tmp_path)
    client.__enter__()
    started = set(threading.enumerate()) - before
    assert {thread.name for thread in started} >= {"youtube", "podcasts", "direct"}
    client.__exit__(None, None, None)
    deadline = time.monotonic() + LIMIT_SECONDS
    while time.monotonic() < deadline and any(thread.is_alive() for thread in started):
        time.sleep(0.01)
    alive = sorted(thread.name for thread in started if thread.is_alive())
    assert alive == [], f"still running after the app stopped: {alive}"


def test_starting_and_stopping_the_whole_app_is_quick(tmp_path):
    started = time.monotonic()
    client = make_client(tmp_path)
    client.__enter__()
    client.__exit__(None, None, None)
    assert time.monotonic() - started < LIMIT_SECONDS * 2


def test_a_worker_that_ignores_the_stop_is_waited_for_only_up_to_the_limit(tmp_path, monkeypatch):
    """The contract the other way round: the join is bounded, a stuck loop cannot hang the stop
    for ever (and the warning names it). Here the limit is shortened to keep the test quick."""
    monkeypatch.setattr("ytp.main.WORKER_STOP_SECONDS", 0.3)
    release = threading.Event()

    def stuck_run(self, stop):  # a loop that ignores both the stop event and wake()
        release.wait(5)

    monkeypatch.setattr("ytp.youtube_jobs.YoutubeWorker.run", stuck_run)
    client = make_client(tmp_path)
    client.__enter__()
    took = stopped_in(client)
    release.set()
    assert 0.25 <= took < 2.0
