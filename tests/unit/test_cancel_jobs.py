"""Cancelling downloads (issue #128): the new end state, the API, the rights and the torrent."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.helpers.accounts_app import db_of, running
from tests.helpers.accounts_app import people as make_people
from tests.helpers.app import stop_download_workers
from tests.helpers.fake_qbittorrent import PASSWORD, USER, FakeQbittorrent, qbit_env
from ytp import accounts, jobs
from ytp import db as dbmod
from ytp.clients.qbittorrent import QbitClient
from ytp.db import Database
from ytp.reconciler import Reconciler

HASH = "0123456789abcdef0123456789abcdef01234567"
MOVIE = {"type": "movies", "title": "Big Buck Bunny", "year": 2008}
YT = {"type": "youtube", "video_id": "dQw4w9WgXcQ", "channel": "Blender", "title": "Bunny"}


class RecordingWorker:
    """What the API talks to: remembers which job it was told to stop."""

    def __init__(self) -> None:
        self.cancelled: list[int] = []
        self.progress: dict[int, int] = {}
        self.details: dict[int, dict] = {}

    def wake(self) -> None:
        pass

    def cancel(self, job_id: int) -> bool:
        self.cancelled.append(job_id)
        return True


@pytest.fixture
def database(tmp_path) -> Iterator[Database]:
    db = Database.open(tmp_path / "app.db")
    yield db
    db.close()


@pytest.fixture
def fake() -> Iterator[FakeQbittorrent]:
    server = FakeQbittorrent().start()
    yield server
    server.stop()


def make_job(db, status="queued", external_id="aaaaaaaaaaa", kind="youtube", metadata=None):
    meta = metadata or (YT if kind == "youtube" else MOVIE)
    job, _ = jobs.submit_job(db, kind, external_id, json.dumps(meta))
    if status == "failed":
        jobs.mark_failed(db, job.id, "boom")
    elif status != "queued":
        assert jobs.transition(db, job.id, status, expected=("queued",))
    return job


def status_of(db, job_id):
    return jobs.get_job(db, job_id).status


# --- the state change ---------------------------------------------------------------------


@pytest.mark.parametrize("status", ["queued", "downloading"])
def test_a_waiting_or_downloading_job_can_be_cancelled(database, status):
    job = make_job(database, status)
    assert jobs.cancel(database, job.id) is True
    stored = jobs.get_job(database, job.id)
    assert (stored.status, stored.error, stored.note) == ("cancelled", None, None)


@pytest.mark.parametrize("status", ["organizing", "done", "failed"])
def test_a_job_in_any_other_status_is_left_alone(database, status):
    job = make_job(database, status)
    assert jobs.cancel(database, job.id) is False
    assert status_of(database, job.id) == status


def test_cancelling_twice_has_one_winner(database):
    job = make_job(database)
    assert [jobs.cancel(database, job.id), jobs.cancel(database, job.id)] == [True, False]
    assert status_of(database, job.id) == "cancelled"


def test_a_job_that_ended_first_cannot_be_cancelled_afterwards(database):
    job = make_job(database, "downloading")
    assert jobs.transition(database, job.id, "organizing", expected=("downloading",))
    assert jobs.cancel(database, job.id) is False  # too late: it is being filed


def test_after_a_cancel_the_worker_cannot_move_the_job_on(database):
    """The worker's own transitions are conditional too: a cancelled job never becomes done."""
    job = make_job(database, "downloading")
    jobs.cancel(database, job.id)
    assert not jobs.transition(database, job.id, "organizing", expected=("downloading",))
    assert not jobs.transition(
        database, job.id, "failed", expected=("queued", "downloading", "organizing"), error="x"
    )
    jobs.mark_failed(database, job.id, "late failure")  # e.g. the hand-over to qBittorrent
    assert status_of(database, job.id) == "cancelled"


def test_a_cancelled_job_is_never_claimed(database):
    job = make_job(database)
    jobs.cancel(database, job.id)
    assert jobs.claim_next_queued(database, "youtube") is None


def test_the_database_accepts_the_new_status(database):
    job = make_job(database)
    with database.transaction() as conn:
        conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = ?", (job.id,))
    assert status_of(database, job.id) == "cancelled"


def test_counts_and_the_finished_list_know_cancelled_jobs(database):
    cancelled = make_job(database, external_id="aaaaaaaaaaa")
    jobs.cancel(database, cancelled.id)
    make_job(database, external_id="bbbbbbbbbbb")
    assert jobs.status_counts(database)["cancelled"] == 1
    assert [job.id for job in jobs.recent_finished(database)] == [cancelled.id]
    assert [job.id for job in jobs.list_jobs(database, status="cancelled")] == [cancelled.id]
    assert [job.id for job in jobs.active_jobs(database)] != [cancelled.id]


def test_submitting_a_cancelled_thing_again_starts_it_again(database):
    job = make_job(database)
    jobs.cancel(database, job.id)
    again, outcome = jobs.submit_job(database, "youtube", "aaaaaaaaaaa", json.dumps(YT))
    assert (outcome, again.id, again.status) == ("requeued", job.id, "queued")


def test_a_poller_does_not_start_a_cancelled_thing_again(database):
    job = make_job(database)
    jobs.cancel(database, job.id)
    again, outcome = jobs.submit_job(
        database, "youtube", "aaaaaaaaaaa", json.dumps(YT), retry_failed=False
    )
    assert (outcome, again.status) == ("duplicate", "cancelled")


# --- the API ------------------------------------------------------------------------------


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)
    with running(tmp_path) as client:
        client.app.state.youtube_worker = RecordingWorker()
        yield client


@pytest.fixture
def people(app_client):
    return make_people(app_client)


def api_job(client, **kw):
    return make_job(db_of(client), **kw)


def own(client, job, account_id):
    accounts.add_job_owner(db_of(client), job.id, account_id)


@pytest.mark.real_auth
@pytest.mark.parametrize("status", ["queued", "downloading"])
def test_the_api_cancels_a_waiting_or_running_job(app_client, people, status):
    job = api_job(app_client, status=status)
    reply = people.admin.post(f"/api/jobs/{job.id}/cancel")
    assert reply.status_code == 200
    body = reply.json()
    assert (body["status"], body["can_cancel"], body["can_retry"]) == ("cancelled", False, True)
    assert status_of(db_of(app_client), job.id) == "cancelled"
    assert app_client.app.state.youtube_worker.cancelled == [job.id]  # the running work is told


@pytest.mark.real_auth
@pytest.mark.parametrize("status", ["done", "failed", "organizing"])
def test_the_api_refuses_a_job_that_is_not_waiting_or_running(app_client, people, status):
    job = api_job(app_client, status=status)
    reply = people.admin.post(f"/api/jobs/{job.id}/cancel")
    assert reply.status_code == 409
    assert status_of(db_of(app_client), job.id) == status
    assert app_client.app.state.youtube_worker.cancelled == []


@pytest.mark.real_auth
def test_a_second_cancel_is_not_an_error(app_client, people):
    job = api_job(app_client)
    first = people.admin.post(f"/api/jobs/{job.id}/cancel")
    second = people.admin.post(f"/api/jobs/{job.id}/cancel")
    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["status"] == "cancelled"
    assert app_client.app.state.youtube_worker.cancelled == [job.id]  # told once, by the winner


@pytest.mark.real_auth
def test_an_unknown_job_is_a_404(app_client, people):
    assert people.admin.post("/api/jobs/9999/cancel").status_code == 404


@pytest.mark.real_auth
def test_a_user_cancels_their_own_job_and_not_somebody_elses(app_client, people):
    mine = api_job(app_client, external_id="aaaaaaaaaaa")
    theirs = api_job(app_client, external_id="bbbbbbbbbbb")
    own(app_client, mine, people.alice_id)
    own(app_client, theirs, people.bob_id)
    assert people.alice.post(f"/api/jobs/{mine.id}/cancel").status_code == 200
    # Somebody else's job looks exactly like one that does not exist.
    assert people.alice.post(f"/api/jobs/{theirs.id}/cancel").status_code == 404
    assert status_of(db_of(app_client), theirs.id) == "queued"
    assert app_client.app.state.youtube_worker.cancelled == [mine.id]


@pytest.mark.real_auth
def test_a_job_nobody_owns_is_the_admins(app_client, people):
    orphan = api_job(app_client)
    assert people.alice.post(f"/api/jobs/{orphan.id}/cancel").status_code == 404
    assert people.admin.post(f"/api/jobs/{orphan.id}/cancel").status_code == 200


@pytest.mark.real_auth
def test_a_visitor_without_a_login_cannot_cancel(app_client, people):
    job = api_job(app_client)
    assert app_client.post(f"/api/jobs/{job.id}/cancel").status_code == 401
    assert status_of(db_of(app_client), job.id) == "queued"


@pytest.mark.real_auth
def test_the_list_and_the_dashboard_say_what_can_be_cancelled_and_what_is_shared(
    app_client, people
):
    waiting = api_job(app_client, external_id="aaaaaaaaaaa")
    done = api_job(app_client, external_id="bbbbbbbbbbb", status="done")
    own(app_client, waiting, people.alice_id)
    own(app_client, waiting, people.bob_id)  # two owners
    rows = {row["id"]: row for row in people.admin.get("/api/jobs").json()["jobs"]}
    assert (rows[waiting.id]["can_cancel"], rows[waiting.id]["shared"]) == (True, True)
    assert (rows[done.id]["can_cancel"], rows[done.id]["shared"]) == (False, False)
    active = people.admin.get("/api/dashboard").json()["active"]
    assert [(row["id"], row["can_cancel"], row["shared"]) for row in active] == [
        (waiting.id, True, True)
    ]


@pytest.mark.real_auth
def test_a_cancelled_job_shows_in_the_lists_and_can_be_retried(app_client, people):
    job = api_job(app_client)
    people.admin.post(f"/api/jobs/{job.id}/cancel")
    listed = people.admin.get("/api/jobs", params={"status": "cancelled"}).json()
    assert [row["id"] for row in listed["jobs"]] == [job.id]
    assert listed["counts"]["cancelled"] == 1
    recent = people.admin.get("/api/dashboard").json()["recent"]
    assert [(row["id"], row["status"], row["can_retry"]) for row in recent] == [
        (job.id, "cancelled", True)
    ]
    assert people.admin.get("/api/dashboard").json()["active"] == []
    retried = people.admin.post(f"/api/jobs/{job.id}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "queued"


@pytest.mark.real_auth
def test_a_cancelled_job_is_not_a_failure_for_the_alerts(app_client, people):
    job = api_job(app_client)
    people.admin.post(f"/api/jobs/{job.id}/cancel")
    # The monitor raises an alert for `failed` jobs only (monitor.py); this one is not among them.
    assert db_of(app_client).query("SELECT id FROM jobs WHERE status = 'failed'") == []


# --- torrents -----------------------------------------------------------------------------


def torrent(hash_=HASH, content_path="/data/downloads/movies/Big Buck Bunny", **extra):
    return {
        "hash": hash_,
        "name": "Big Buck Bunny",
        "state": "downloading",
        "progress": 0.4,
        "category": "movies",
        "content_path": content_path,
        "save_path": str(Path(content_path).parent),
        **extra,
    }


def in_downloads(client, name="Big Buck Bunny") -> str:
    """Where qBittorrent keeps a torrent of the app: inside the app's downloads folder."""
    return str(client.app.state.settings.downloads_dir / "movies" / name)


@pytest.fixture
def qbit_client(tmp_path, monkeypatch, fake):
    stop_download_workers(monkeypatch)
    with running(tmp_path, **qbit_env(fake)) as client:  # its own reconciler first runs after 30 s
        yield client


def magnet_job(client, status="queued"):
    return make_job(db_of(client), status, HASH, "magnet", MOVIE)


@pytest.mark.real_auth
def test_cancelling_a_torrent_removes_it_with_its_files(qbit_client, fake):
    people = make_people(qbit_client)
    fake.torrents = [torrent(content_path=in_downloads(qbit_client))]
    job = magnet_job(qbit_client, "downloading")
    reply = people.admin.post(f"/api/jobs/{job.id}/cancel")
    assert reply.status_code == 200
    assert reply.json()["status"] == "cancelled"
    [call] = fake.calls("torrents/delete")
    assert call.form == {"hashes": [HASH], "deleteFiles": ["true"]}
    assert fake.torrents == []


@pytest.mark.real_auth
def test_files_outside_downloads_are_never_deleted(qbit_client, fake):
    people = make_people(qbit_client)
    fake.torrents = [torrent(content_path="/data/Filme/Big Buck Bunny", save_path="/data/Filme")]
    job = magnet_job(qbit_client)
    assert people.admin.post(f"/api/jobs/{job.id}/cancel").status_code == 200
    [call] = fake.calls("torrents/delete")
    assert call.form["deleteFiles"] == ["false"]  # the torrent goes, the files stay


@pytest.mark.real_auth
def test_a_torrent_qbittorrent_never_got_is_no_problem(qbit_client, fake):
    people = make_people(qbit_client)
    job = magnet_job(qbit_client)
    assert people.admin.post(f"/api/jobs/{job.id}/cancel").status_code == 200
    assert fake.calls("torrents/delete") == []


@pytest.mark.real_auth
def test_a_cancel_stands_when_qbittorrent_refuses_and_the_reconciler_finishes_it(qbit_client, fake):
    people = make_people(qbit_client)
    fake.torrents = [torrent(content_path=in_downloads(qbit_client))]
    job = magnet_job(qbit_client, "downloading")
    fake.delete_status = 500
    reply = people.admin.post(f"/api/jobs/{job.id}/cancel")
    assert reply.status_code == 200  # the job is cancelled; only the cleanup is still open
    assert status_of(db_of(qbit_client), job.id) == "cancelled"
    assert len(fake.torrents) == 1
    fake.delete_status = 200
    reconciler = Reconciler(
        db_of(qbit_client),
        QbitClient(fake.url, USER, PASSWORD, timeout=3),
        downloads_dir=qbit_client.app.state.settings.downloads_dir,
    )
    result = reconciler.run_once()
    assert result.cancel_removed == [HASH]
    assert fake.torrents == []
    assert status_of(db_of(qbit_client), job.id) == "cancelled"  # not touched otherwise


@pytest.mark.real_auth
def test_sending_a_cancelled_magnet_again_starts_it_again(qbit_client, fake):
    people = make_people(qbit_client)
    job = magnet_job(qbit_client)
    assert people.admin.post(f"/api/jobs/{job.id}/cancel").status_code == 200
    reply = people.admin.post(
        "/api/magnet", json={"magnet": f"magnet:?xt=urn:btih:{HASH}", "metadata": MOVIE}
    )
    assert reply.status_code == 201
    assert reply.json()["duplicate"] is False
    assert status_of(db_of(qbit_client), job.id) == "queued"
    assert len(fake.calls("torrents/add")) == 1


@pytest.mark.real_auth
def test_retrying_a_cancelled_torrent_hands_it_to_qbittorrent_again(qbit_client, fake):
    people = make_people(qbit_client)
    job = magnet_job(qbit_client)
    people.admin.post(f"/api/jobs/{job.id}/cancel")
    reply = people.admin.post(f"/api/jobs/{job.id}/retry")
    assert reply.status_code == 200
    assert reply.json()["status"] == "queued"
    assert len(fake.calls("torrents/add")) == 1


def test_the_reconciler_leaves_an_old_cancel_alone(fake, database):
    """After a day the torrent is the user's business again (e.g. added by hand)."""
    job = make_job(database, "downloading", HASH, "magnet", MOVIE)
    jobs.cancel(database, job.id)
    fake.torrents = [torrent()]
    later = datetime.now(UTC) + timedelta(hours=30)
    reconciler = Reconciler(
        database, QbitClient(fake.url, USER, PASSWORD, timeout=3), now=lambda: later
    )
    assert reconciler.run_once().cancel_removed == []
    assert len(fake.torrents) == 1


def test_the_reconciler_does_not_revive_a_cancelled_job(fake, database):
    job = make_job(database, "downloading", HASH, "magnet", MOVIE)
    jobs.cancel(database, job.id)
    fake.torrents = [torrent(state="uploading", progress=1.0)]  # it had just finished
    organized: list[int] = []
    reconciler = Reconciler(
        database,
        QbitClient(fake.url, USER, PASSWORD, timeout=3),
        lambda job, torrent: organized.append(job.id),
    )
    reconciler.run_once()
    assert organized == []
    assert status_of(database, job.id) == "cancelled"


# --- the migration ------------------------------------------------------------------------------


def test_migration_0022_allows_cancelled_and_keeps_everything_else(tmp_path):
    """A table rebuild must keep rows, ids, columns, indexes, triggers and the id counter; only
    the list of allowed statuses grows."""
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version < 22])
    conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "INSERT INTO jobs (id, type, external_id, status, priority, note, queue_position) "
        "VALUES (7, 'magnet', 'aaaa', 'failed', 1, 'n', 3)"
    )
    conn.execute(
        "INSERT INTO accounts (id, username, password_hash, role) VALUES (5, 'alice', 'x', 'user')"
    )
    conn.execute("INSERT INTO job_owners (job_id, account_id) VALUES (7, 5)")
    conn.execute("INSERT INTO job_dismissals (job_id, account_id) VALUES (7, 5)")
    conn.execute("COMMIT")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE jobs SET status = 'cancelled'")

    def schema():
        columns = {
            (r["name"], r["type"].upper(), r["notnull"], r["dflt_value"], r["pk"])
            for r in conn.execute("PRAGMA table_info(jobs)")
        }
        indexes = {
            r["name"]
            for r in conn.execute("PRAGMA index_list(jobs)")
            if r["origin"] == "c"  # named indexes, not the ones a constraint makes
        }
        triggers = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'jobs'"
            )
        }
        sequence = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'jobs'").fetchone()
        return columns, indexes, triggers, sequence[0]

    before = schema()
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 22]) == [
        "0022_cancelled_jobs.sql"
    ]
    assert schema() == before
    row = conn.execute("SELECT * FROM jobs").fetchone()
    assert (row["id"], row["status"], row["priority"], row["note"], row["queue_position"]) == (
        7,
        "failed",
        1,
        "n",
        3,
    )
    assert conn.execute("SELECT account_id FROM job_owners WHERE job_id = 7").fetchone()[0] == 5
    assert conn.execute("SELECT 1 FROM job_dismissals WHERE job_id = 7").fetchone()
    conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = 7")  # now allowed ...
    assert not conn.execute("SELECT 1 FROM job_dismissals WHERE job_id = 7").fetchone()  # trigger
    with pytest.raises(sqlite3.IntegrityError):  # ... and nothing else is
        conn.execute("UPDATE jobs SET status = 'paused' WHERE id = 7")
