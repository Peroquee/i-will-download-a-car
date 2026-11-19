"""Download again (issue #138): a finished job can be queued once more when a person says yes.

One server path: `jobs.submit_job(..., redownload=True)` for a `done` job. Every route that starts
a download answers a finished duplicate with `can_redownload` and takes `"redownload": true`; the
job list has `POST /api/jobs/{id}/redownload`. Nothing automatic ever passes it. The file rules
(a file that is still there is never copied again) and the torrent rules (a torrent that
qBittorrent still has is revived, not added again) are pinned here too."""

# ruff: noqa: F401, F811

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from tests.helpers.accounts_app import db_of
from tests.unit.test_cancel_jobs import (
    HASH,
    MOVIE,
    YT,
    api_job,
    app_client,
    database,
    fake,
    magnet_job,
    make_job,
    own,
    people,
    qbit_client,
    status_of,
    torrent,
)
from ytp import accounts, jobs
from ytp.submit import duplicate_fields, queue_job

pytestmark = pytest.mark.unit

APP = Path(__file__).resolve().parents[2] / "app" / "ytp"


def raw(db, job_id):
    return dict(db.query("SELECT * FROM jobs WHERE id = ?", (job_id,))[0])


# --- the one server function -----------------------------------------------------------------


def done_job(db, **extra):
    job = make_job(db, "done", **extra)
    with db.transaction() as conn:
        conn.execute(
            "UPDATE jobs SET error = 'old error', note = 'old note', failure_kind = 'network', "
            "progress_bytes = 99, progress_at = '2026-01-01T00:00:00Z', priority = 1, "
            "backcatalog_run_id = NULL WHERE id = ?",
            (job.id,),
        )
    return jobs.get_job(db, job.id)


def test_a_finished_duplicate_is_only_a_duplicate_until_the_person_says_yes(database):
    job = done_job(database)
    again, outcome = jobs.submit_job(database, "youtube", job.external_id, json.dumps(YT))
    assert (outcome, again.id, again.status) == ("duplicate", job.id, "done")
    assert jobs.can_redownload(again) is True
    assert duplicate_fields(again) == {"duplicate": True, "can_redownload": True}


def test_yes_queues_the_same_job_again_like_a_retry_with_everything_reset(database):
    job = done_job(database)
    new_meta = json.dumps({**YT, "title": "New Title"})
    again, outcome = jobs.submit_job(
        database, "youtube", job.external_id, new_meta, redownload=True
    )
    assert (outcome, again.id, again.status) == ("requeued", job.id, "queued")
    row = raw(database, job.id)
    assert (row["error"], row["note"], row["failure_kind"]) == (None, None, None)
    assert (row["progress_bytes"], row["progress_at"]) == (None, None)
    assert "New Title" in row["metadata"]
    assert row["priority"] == 0, "the new request's priority, not the old job's"
    # the queue position goes to the end, behind what already waits
    other = make_job(database, external_id="bbbbbbbbbbb")
    jobs.cancel(database, other.id)  # not waiting any more
    waiting = make_job(database, external_id="ccccccccccc")
    second_job = done_job(database, external_id="ddddddddddd")
    jobs.submit_job(database, "youtube", second_job.external_id, new_meta, redownload=True)
    assert (
        raw(database, second_job.id)["queue_position"] > raw(database, waiting.id)["queue_position"]
    )


def test_a_job_that_a_back_catalogue_run_made_is_no_run_job_any_more_when_a_person_asks(database):
    job = make_job(database, "done")
    with database.transaction() as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("UPDATE jobs SET backcatalog_run_id = 7 WHERE id = ?", (job.id,))
    again, outcome = jobs.submit_job(
        database, "youtube", job.external_id, json.dumps(YT), redownload=True
    )
    assert outcome == "requeued"
    assert raw(database, again.id)["backcatalog_run_id"] is None, "a person asked: not throttled"


@pytest.mark.parametrize("status", ["queued", "downloading", "organizing"])
def test_an_active_job_is_never_started_a_second_time_even_when_asked(database, status):
    job = make_job(database, status)
    again, outcome = jobs.submit_job(
        database, "youtube", job.external_id, json.dumps(YT), redownload=True
    )
    assert (outcome, again.status) == ("duplicate", status)
    assert jobs.can_redownload(again) is False
    assert duplicate_fields(again) == {"duplicate": True, "can_redownload": False}
    assert raw(database, job.id)["status"] == status


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_a_failed_or_cancelled_job_is_still_retried_by_a_submit(database, status):
    job = make_job(database, "failed" if status == "failed" else "queued")
    if status == "cancelled":
        jobs.cancel(database, job.id)
    again, outcome = jobs.submit_job(database, "youtube", job.external_id, json.dumps(YT))
    assert (outcome, again.status) == ("requeued", "queued")
    assert duplicate_fields(again)["can_redownload"] is False


def test_the_account_that_asked_becomes_an_owner_and_sees_the_job_again(database, tmp_path):
    first = accounts.create(database, "alice", "a-long-password-1")
    second = accounts.create(database, "bob", "a-long-password-2")
    job = done_job(database)
    accounts.add_job_owner(database, job.id, first.id)
    with database.transaction() as conn:  # e.g. it failed once, was dismissed, and finished later
        conn.execute(
            "INSERT INTO job_dismissals (job_id, account_id) VALUES (?, ?)", (job.id, second.id)
        )
    assert jobs.dismissed_ids(database, second.id, [job.id]) == {job.id}
    _, outcome = queue_job(
        database,
        second.id,
        lambda: jobs.submit_job(
            database, "youtube", job.external_id, json.dumps(YT), redownload=True
        ),
        event="test download again",
    )
    assert outcome == "requeued"
    assert accounts.owns_job(database, job.id, second.id)
    assert accounts.owns_job(database, job.id, first.id), "the first owner stays"
    assert jobs.dismissed_ids(database, second.id, [job.id]) == set()


def test_a_question_that_is_answered_no_changes_nothing(database):
    job = done_job(database)
    before = raw(database, job.id)
    _, outcome = jobs.submit_job(database, "youtube", job.external_id, json.dumps(YT))
    assert outcome == "duplicate"
    assert raw(database, job.id) == before


# --- nothing automatic ever asks -------------------------------------------------------------


def test_only_the_routes_that_ask_a_person_pass_redownload():
    """The poller, the subscriptions, the back catalogues and the podcast poller never re-download:
    a file the person deleted stays deleted (#138). A source scan: `redownload` is only named in
    the modules of the routes that carry the person's answer."""
    allowed = {
        "jobs.py",
        "jobs_api.py",
        "api.py",
        "search_download.py",
        "search_podcasts.py",
        "podcasts_api.py",
        "submit.py",
    }
    found = set()
    for path in APP.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg == "redownload":
                found.add(path.name)
    assert found <= allowed, found - allowed
    for never in (
        "subscription_poller.py",
        "podcast_jobs.py",
        "backcatalog.py",
        "podcast_backlog.py",
        "channel_videos.py",
    ):
        assert never not in found, never


def test_a_done_video_stays_done_for_the_poller_and_the_back_catalogue(database):
    job = make_job(database, "done")
    for retry_failed in (False, True):
        again, outcome = jobs.submit_job(
            database,
            "youtube",
            job.external_id,
            json.dumps(YT),
            retry_failed=retry_failed,
            backcatalog_run_id=3,
        )
        assert (outcome, again.status) == ("duplicate", "done")
    assert status_of(database, job.id) == "done"
    assert raw(database, job.id)["backcatalog_run_id"] is None


# --- the job list: POST /api/jobs/{id}/redownload ---------------------------------------------


@pytest.mark.real_auth
def test_the_job_list_and_the_dashboard_say_which_job_can_be_downloaded_again(app_client, people):
    done = api_job(app_client, external_id="aaaaaaaaaaa", status="done")
    waiting = api_job(app_client, external_id="bbbbbbbbbbb")
    failed = api_job(app_client, external_id="ccccccccccc", status="failed")
    rows = {row["id"]: row for row in people.admin.get("/api/jobs").json()["jobs"]}
    assert rows[done.id]["can_redownload"] is True
    assert rows[waiting.id]["can_redownload"] is False
    assert rows[failed.id]["can_redownload"] is False
    recent = {row["id"]: row for row in people.admin.get("/api/dashboard").json()["recent"]}
    assert recent[done.id]["can_redownload"] is True
    assert recent[failed.id]["can_redownload"] is False
    # a job that waits is in the active list, which has no such action
    active = people.admin.get("/api/dashboard").json()["active"]
    assert [row["id"] for row in active] == [waiting.id]
    assert "can_redownload" not in active[0] or active[0]["can_redownload"] is False


@pytest.mark.real_auth
def test_a_finished_job_is_queued_again_from_the_job_list_and_its_worker_is_woken(
    app_client, people
):
    job = api_job(app_client, status="done")
    own(app_client, job, people.alice_id)
    with db_of(app_client).transaction() as conn:
        conn.execute(
            "INSERT INTO job_dismissals (job_id, account_id) VALUES (?, ?)",
            (job.id, people.alice_id),
        )
    woken = []
    app_client.app.state.youtube_worker.wake = lambda: woken.append(1)
    reply = people.alice.post(f"/api/jobs/{job.id}/redownload")
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert (body["id"], body["status"], body["can_redownload"], body["can_retry"]) == (
        job.id, "queued", False, False,
    )  # fmt: skip
    assert status_of(db_of(app_client), job.id) == "queued"
    assert woken == [1]
    assert jobs.dismissed_ids(db_of(app_client), people.alice_id, [job.id]) == set()


@pytest.mark.real_auth
@pytest.mark.parametrize("status", ["queued", "downloading", "organizing", "failed", "cancelled"])
def test_only_a_finished_job_can_be_downloaded_again(app_client, people, status):
    job = api_job(app_client, status="queued" if status == "cancelled" else status)
    if status == "cancelled":
        jobs.cancel(db_of(app_client), job.id)
    before = raw(db_of(app_client), job.id)
    woken = []
    app_client.app.state.youtube_worker.wake = lambda: woken.append(1)
    assert people.admin.post(f"/api/jobs/{job.id}/redownload").status_code == 409
    assert raw(db_of(app_client), job.id) == before
    assert woken == []


@pytest.mark.real_auth
def test_a_job_the_account_cannot_see_is_a_404_never_a_403(app_client, people):
    mine = api_job(app_client, external_id="aaaaaaaaaaa", status="done")
    theirs = api_job(app_client, external_id="bbbbbbbbbbb", status="done")
    own(app_client, mine, people.alice_id)
    own(app_client, theirs, people.bob_id)
    assert people.alice.post(f"/api/jobs/{theirs.id}/redownload").status_code == 404
    assert people.alice.post("/api/jobs/9999/redownload").status_code == 404
    assert status_of(db_of(app_client), theirs.id) == "done"
    assert people.alice.post(f"/api/jobs/{mine.id}/redownload").status_code == 200
    # the admin sees every job
    assert people.admin.post(f"/api/jobs/{theirs.id}/redownload").status_code == 200


@pytest.mark.real_auth
def test_a_visitor_without_a_login_cannot_download_again(app_client, people):
    job = api_job(app_client, status="done")
    assert app_client.post(f"/api/jobs/{job.id}/redownload").status_code == 401
    assert status_of(db_of(app_client), job.id) == "done"


@pytest.mark.real_auth
def test_the_asking_account_becomes_an_owner_of_a_job_it_could_see_as_admin(app_client, people):
    job = api_job(app_client, status="done")
    assert people.admin.post(f"/api/jobs/{job.id}/redownload").status_code == 200
    admin_id = db_of(app_client).query("SELECT id FROM accounts WHERE role = 'admin'")[0][0]
    assert accounts.owns_job(db_of(app_client), job.id, admin_id)


@pytest.mark.real_auth
def test_a_subscriptions_or_back_catalogues_job_is_a_normal_one_when_a_person_asks(
    app_client, people
):
    job = api_job(
        app_client,
        status="done",
        metadata={**YT, "from_subscription": True, "backcatalog": True},
    )
    assert people.admin.post(f"/api/jobs/{job.id}/redownload").status_code == 200
    stored = jobs.get_job(db_of(app_client), job.id)
    assert "backcatalog" not in stored.metadata
    assert "from_subscription" not in stored.metadata


# --- a torrent: still in qBittorrent, or gone ------------------------------------------------


@pytest.mark.real_auth
def test_a_torrent_that_qbittorrent_still_has_is_revived_not_added_again(qbit_client, fake):
    people = make_people_for(qbit_client)
    job = magnet_job(qbit_client, "done")
    fake.torrents = [torrent(state="uploading", progress=1.0)]
    reply = people.admin.post(f"/api/jobs/{job.id}/redownload")
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "queued"
    assert fake.calls("torrents/add") == [], "a torrent qBittorrent has would be refused: not added"
    assert fake.calls("torrents/recheck") == [], "a healthy finished torrent needs nothing"


@pytest.mark.real_auth
def test_a_torrent_whose_files_are_gone_is_re_checked_so_qbittorrent_downloads_it_again(
    qbit_client, fake
):
    people = make_people_for(qbit_client)
    job = magnet_job(qbit_client, "done")
    fake.torrents = [torrent(state="missingFiles", progress=1.0)]
    assert people.admin.post(f"/api/jobs/{job.id}/redownload").status_code == 200
    assert fake.calls("torrents/add") == []
    assert len(fake.calls("torrents/recheck")) == 1


@pytest.mark.real_auth
def test_a_torrent_qbittorrent_no_longer_has_is_added_again(qbit_client, fake):
    people = make_people_for(qbit_client)
    job = magnet_job(qbit_client, "done")
    fake.torrents = []
    reply = people.admin.post(f"/api/jobs/{job.id}/redownload")
    assert reply.status_code == 200, reply.text
    assert reply.json()["status"] == "queued"
    (call,) = fake.calls("torrents/add")
    assert call.form["urls"] == [f"magnet:?xt=urn:btih:{HASH}"]
    assert call.form["category"] == ["movies"]


@pytest.mark.real_auth
def test_qbittorrent_refusing_the_torrent_fails_the_job_again_with_the_reason(qbit_client, fake):
    people = make_people_for(qbit_client)
    job = magnet_job(qbit_client, "done")
    fake.torrents = []
    fake.add_result = "Fails."
    reply = people.admin.post(f"/api/jobs/{job.id}/redownload")
    assert reply.status_code == 502
    assert status_of(db_of(qbit_client), job.id) == "failed"


@pytest.mark.real_auth
def test_a_re_submitted_failed_magnet_is_revived_when_qbittorrent_still_has_it(qbit_client, fake):
    """The fix that came with the shared function: sending the magnet of a FAILED job whose
    torrent is still in qBittorrent used to add it again, which qBittorrent refuses."""
    people = make_people_for(qbit_client)
    job = magnet_job(qbit_client, "failed")
    fake.torrents = [torrent(state="error", progress=0.5)]
    reply = people.admin.post(
        "/api/magnet", json={"magnet": f"magnet:?xt=urn:btih:{HASH}", "metadata": MOVIE}
    )
    assert reply.status_code == 201, reply.text
    assert fake.calls("torrents/add") == []
    assert len(fake.calls("torrents/recheck")) == 1
    assert status_of(db_of(qbit_client), job.id) == "queued"


@pytest.mark.real_auth
def test_a_finished_magnet_sent_again_asks_first_and_then_queues_it(qbit_client, fake):
    people = make_people_for(qbit_client)
    job = magnet_job(qbit_client, "done")
    body = {"magnet": f"magnet:?xt=urn:btih:{HASH}", "metadata": MOVIE}
    asked = people.admin.post("/api/magnet", json=body)
    assert asked.status_code == 200
    assert asked.json()["duplicate"] is True
    assert asked.json()["can_redownload"] is True
    assert status_of(db_of(qbit_client), job.id) == "done"
    assert fake.calls("torrents/add") == []
    fake.torrents = []
    yes = people.admin.post("/api/magnet", json={**body, "redownload": True})
    assert yes.status_code == 201, yes.text
    assert yes.json()["duplicate"] is False
    assert yes.json()["status"] == "queued"
    assert len(fake.calls("torrents/add")) == 1


@pytest.mark.real_auth
def test_redownload_must_be_a_real_boolean(qbit_client, fake):
    people = make_people_for(qbit_client)
    magnet_job(qbit_client, "done")
    bad = people.admin.post(
        "/api/magnet",
        json={"magnet": f"magnet:?xt=urn:btih:{HASH}", "metadata": MOVIE, "redownload": "yes"},
    )
    assert bad.status_code == 422


def make_people_for(client):
    from tests.helpers.accounts_app import people as make_people

    return make_people(client)
