"""How the app's scheduler starts in a test and in production (#151).

Production: the reconciler, the priority manager and the pollers run once at once, so a restart
does not leave a finished torrent unnoticed for 30 s. Tests: an app starts quiet (tests/conftest.py),
so no tick races the test's own arrangement. The first test pins the production behaviour: it fails
if the quiet scheduler ever leaks into the app itself, or if a job loses its immediate first run."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest

from tests.helpers.accounts_app import running
from tests.helpers.app import stop_download_workers
from tests.helpers.fake_qbittorrent import FakeQbittorrent, qbit_env
from ytp.reconciler import RECONCILE_JOB_ID

pytestmark = pytest.mark.unit


@pytest.fixture
def fake():
    server = FakeQbittorrent().start()
    yield server
    server.stop()


@pytest.mark.live_scheduler
def test_the_real_app_runs_its_reconciler_and_priority_manager_at_start(
    tmp_path, monkeypatch, fake
):
    stop_download_workers(monkeypatch)
    with running(tmp_path, **qbit_env(fake)):
        deadline = (
            time.monotonic() + 15
        )  # a real condition, not a guess: the first tick asked qBittorrent
        while not fake.seen and time.monotonic() < deadline:
            time.sleep(0.05)
        assert fake.seen, (
            "no scheduler job ran at start: the quiet scheduler leaked into production"
        )


def test_an_app_built_in_a_test_starts_quiet(tmp_path, monkeypatch, fake):
    stop_download_workers(monkeypatch)
    with running(tmp_path, **qbit_env(fake)) as client:
        job = client.app.state.scheduler._scheduler.get_job(RECONCILE_JOB_ID)
        assert job is not None
        # not "now": the first run is one interval away, longer than a test
        assert (job.next_run_time - datetime.now(UTC)).total_seconds() > 10
        assert fake.seen == []
