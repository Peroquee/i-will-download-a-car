# ruff: noqa: E501
"""The back catalogue routes (issue #137): who may use them, what they answer, the listing errors,
the subscription list's `backcatalog` field and the retry from the job list."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.helpers.accounts_app import db_of, running
from tests.helpers.accounts_app import people as make_people
from tests.helpers.app import stop_download_workers
from tests.helpers.feedxml import CID
from tests.unit.test_backcatalog import FakeLister, entry, vid
from ytp import accounts, backcatalog, jobs, subscriptions
from ytp.backcatalog import Backcatalog, BackcatalogManager
from ytp.youtube import ProbeError
from ytp.youtube_jobs import JOB_TYPE

pytestmark = [pytest.mark.real_auth]


class Woken:
    def __init__(self):
        self.count = 0
        self.progress = {}
        self.details = {}

    def wake(self):
        self.count += 1


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)  # the real worker thread must not claim the test's jobs
    with running(tmp_path) as client:
        db = db_of(client)
        worker = Woken()
        lister = FakeLister([entry(n) for n in range(1, 7)])
        client.app.state.youtube_worker = worker
        client.app.state.backcatalog = Backcatalog(db, lister, worker, rate_limit=1024**2)
        client.app.state.backcatalog_manager = BackcatalogManager(db, subscriptions.get, worker)
        client.lister = lister
        yield client


@pytest.fixture
def people(app_client):
    return make_people(app_client)


@pytest.fixture
def sub(app_client, people):
    """A channel that alice follows."""
    db = db_of(app_client)
    channel, _ = subscriptions.add(db, CID, "Blender")
    accounts.follow(db, "channel", channel.id, people.alice_id)
    return channel


def url(sub, tail=""):
    return f"/api/subscriptions/{sub.id}/backcatalog{tail}"


# --- the question and the start ---------------------------------------------------------------------------------


def test_the_preview_counts_and_changes_nothing(app_client, people, sub):
    answer = people.alice.post(url(sub, "/preview"))
    assert answer.status_code == 200
    body = answer.json()
    assert body["count"] == 6
    assert body["listed"] == 6
    assert body["known"] == 0
    assert body["skipped"] == {"live": 0, "premiere": 0, "short": 0}
    assert body["estimate_bytes"]
    assert body["estimate_partial"] is False
    assert body["rate_limit"] == 1024**2
    assert body["run"] is None
    assert jobs.queue_length(db_of(app_client)) == 0
    assert backcatalog.get_run(db_of(app_client), sub.id) is None


def test_start_queues_a_few_jobs_at_once_and_the_list_shows_the_run(app_client, people, sub):
    started = people.alice.post(url(sub))
    assert started.status_code == 201
    run = started.json()["run"]
    assert (run["status"], run["total"], run["done"], run["waiting"]) == ("running", 6, 0, 3)
    assert app_client.app.state.youtube_worker.count >= 1, "the worker is woken"
    listed = people.alice.get("/api/subscriptions").json()["subscriptions"][0]
    assert listed["backcatalog"]["total"] == 6
    assert listed["backcatalog"]["status"] == "running"
    jobs_answer = people.alice.get("/api/jobs").json()["jobs"]
    assert len(jobs_answer) == 3
    assert all(job["backcatalog"] is True for job in jobs_answer)
    # a second start is refused
    assert people.alice.post(url(sub)).status_code == 409


def test_a_subscription_without_a_run_has_none(app_client, people, sub):
    assert people.alice.get("/api/subscriptions").json()["subscriptions"][0]["backcatalog"] is None


def test_pause_continue_and_cancel(app_client, people, sub):
    people.alice.post(url(sub))
    paused = people.alice.post(url(sub, "/pause"))
    assert paused.status_code == 200
    assert paused.json()["run"]["status"] == "paused"
    assert paused.json()["run"]["reason"] == "manual"
    assert people.alice.post(url(sub, "/pause")).status_code == 409
    resumed = people.alice.post(url(sub, "/continue"))
    assert resumed.status_code == 200
    assert resumed.json()["run"]["status"] == "running"
    assert people.alice.post(url(sub, "/continue")).status_code == 409
    cancelled = people.alice.post(url(sub, "/cancel"))
    assert cancelled.status_code == 200
    assert cancelled.json()["run"]["status"] == "cancelled"
    assert jobs.queue_length(db_of(app_client)) == 0, "the waiting jobs are gone"
    assert people.alice.post(url(sub, "/cancel")).status_code == 409
    assert people.alice.post(url(sub, "/pause")).status_code == 409
    # a new run may start once the old one ended
    assert people.alice.post(url(sub)).status_code == 201


def test_a_channel_without_a_run_answers_404_to_the_controls(app_client, people, sub):
    for action in ("pause", "continue", "cancel"):
        assert people.alice.post(url(sub, "/" + action)).status_code == 404


# --- rights -----------------------------------------------------------------------------------------------------


def test_only_a_follower_or_an_admin_may_use_it(app_client, people, sub):
    for tail in ("/preview", "", "/pause", "/continue", "/cancel"):
        assert people.bob.post(url(sub, tail)).status_code == 404, tail
    assert backcatalog.get_run(db_of(app_client), sub.id) is None
    assert people.admin.post(url(sub, "/preview")).status_code == 200
    # the run is shared like the subscription: another follower sees and controls it
    people.alice.post(url(sub))
    accounts.follow(db_of(app_client), "channel", sub.id, people.bob_id)
    assert (
        people.bob.get("/api/subscriptions").json()["subscriptions"][0]["backcatalog"]["status"]
        == "running"
    )
    assert people.bob.post(url(sub, "/pause")).status_code == 200


def test_a_signed_out_browser_gets_nothing(app_client, sub):
    anonymous = SimpleNamespace(post=app_client.post)
    for tail in ("/preview", ""):
        assert anonymous.post(url(sub, tail)).status_code == 401


def test_an_unknown_subscription_is_404(app_client, people):
    assert people.admin.post("/api/subscriptions/999/backcatalog/preview").status_code == 404


# --- YouTube says no --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "status"), [("bot_check", 502), ("network", 502), ("timeout", 504)]
)
def test_a_listing_error_is_reported_and_nothing_is_started(app_client, people, sub, kind, status):
    app_client.lister.error = ProbeError(kind, "YouTube said no")
    for tail in ("/preview", ""):
        answer = people.alice.post(url(sub, tail))
        assert answer.status_code == status
        assert answer.json() == {"detail": "YouTube said no", "kind": kind}
    assert backcatalog.get_run(db_of(app_client), sub.id) is None


# --- the job list -----------------------------------------------------------------------------------------------


def test_a_back_catalogue_job_retried_from_the_job_list_stays_throttled(app_client, people, sub):
    people.alice.post(url(sub))
    db = db_of(app_client)
    job = jobs.find_job(db, JOB_TYPE, vid(1))
    assert jobs.transition(
        db, job.id, "failed", expected=("queued",), error="boom", failure_kind="network"
    )
    # the job list shows it as failed and retryable, and it is the account's own job
    mine = {j["id"]: j for j in people.alice.get("/api/jobs").json()["jobs"]}
    assert mine[job.id]["can_retry"] is True
    assert mine[job.id]["backcatalog"] is True
    retried = people.alice.post(f"/api/jobs/{job.id}/retry")
    assert retried.status_code == 200, retried.text
    again = jobs.get_job(db, job.id)
    assert again.status == "queued"
    assert again.backcatalog_run_id == backcatalog.get_run(db, sub.id).id
    assert again.metadata["backcatalog"] is True
    assert retried.json()["backcatalog"] is True
