"""SponsorBlock settings (issue #152): the migration, the server default, the per-subscription
override, the per-download choice, and how the value travels from them to the yt-dlp options.
The resolution (#47, #65, #79) is the model: the same right, the same precedence."""

# ruff: noqa: E501

from __future__ import annotations

import json
import random
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.helpers.accounts_app import ADMIN, client_for
from tests.helpers.app import stop_download_workers
from tests.helpers.fakes import FakeFeeds
from tests.helpers.feedxml import CID, feed
from tests.helpers.feedxml import entry as feed_entry
from tests.unit.test_backcatalog import JOB_TYPE, Setup, entry, vid
from tests.unit.test_resolution import (
    NOW,
    app,
    make_user,
    metadata_of,
    poller_database,
    post_download,
    queued_metadata,
)
from ytp import accounts, jobs, sponsorblock, subscriptions
from ytp import db as dbmod
from ytp.db import Database
from ytp.subscription_poller import SubscriptionPoller
from ytp.youtube_download import DownloadFailed, YoutubeDownloader
from ytp.youtube_jobs import YoutubeJobMetadata, job_external_id

pytestmark = [pytest.mark.unit, pytest.mark.real_auth]  # the rights of real accounts are tested


@pytest.fixture
def db(tmp_path):  # the database of the back-catalogue test below
    database = Database.open(tmp_path / "app.db")
    yield database
    database.close()


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    stop_download_workers(monkeypatch)
    with app(tmp_path) as client:
        yield client


# --- the migration ------------------------------------------------------------------------------------


def test_the_migration_adds_one_nullable_checked_column_and_keeps_every_row(tmp_path):
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version < 29])
    conn.execute(
        "INSERT INTO subscriptions (channel_id, channel_name, backfill, target, audio_only) "
        "VALUES (?, 'Blender', 0, 'video', 0)",
        (CID,),
    )
    before = [tuple(row) for row in conn.execute("SELECT * FROM subscriptions")]
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 29]) == [
        "0029_sponsorblock.sql"
    ]  # later ones: their own tests
    assert [tuple(row)[:-1] for row in conn.execute("SELECT * FROM subscriptions")] == before
    assert conn.execute("SELECT sponsorblock FROM subscriptions").fetchone()[0] is None
    for good in ("off", "mark", "remove", None):
        conn.execute("UPDATE subscriptions SET sponsorblock = ?", (good,))
    for bad in ("MARK", "", "cut", 1):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE subscriptions SET sponsorblock = ?", (bad,))
    # the previous release does not know the column and still inserts
    conn.execute(
        "INSERT INTO subscriptions (channel_id, channel_name, backfill, target, audio_only) "
        "VALUES (?, 'Other', 0, 'video', 0)",
        ("UC" + "b" * 22,),
    )
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_the_migration_is_additive_only():
    sql = (Path(dbmod.__file__).parent / "migrations" / "0029_sponsorblock.sql").read_text(
        encoding="utf-8"
    )
    statements = [
        line
        for line in sql.upper().splitlines()
        if not line.strip().startswith("--") and line.strip()
    ]
    text = " ".join(statements)
    assert text.startswith("ALTER TABLE SUBSCRIPTIONS ADD COLUMN SPONSORBLOCK TEXT NULL")
    assert "DROP" not in text
    assert "DELETE" not in text


# --- the server default -------------------------------------------------------------------------------


def test_the_factory_default_is_mark_with_the_three_categories(app_client):
    body = client_for(app_client, ADMIN).get("/api/settings/defaults").json()
    assert body["sponsorblock"] == "mark"
    assert body["sponsorblock_categories"] == ["sponsor", "selfpromo", "interaction"]
    assert body["custom"]["sponsorblock"] is False
    assert body["custom"]["sponsorblock_categories"] is False
    assert body["limits"]["sponsorblock_modes"] == ["off", "mark", "remove"]
    assert body["limits"]["sponsorblock_categories"] == {
        "default": ["sponsor", "selfpromo", "interaction"],
        "optional": ["intro", "outro", "preview", "filler"],
    }


def test_an_admin_sets_the_mode_and_the_categories_and_can_reset_them(app_client):
    boss = client_for(app_client, ADMIN)
    saved = boss.patch(
        "/api/settings/defaults",
        json={
            "sponsorblock": "remove",
            "sponsorblock_categories": ["interaction", "sponsor", "intro", "sponsor"],
        },
    )
    assert saved.status_code == 200
    assert saved.json()["sponsorblock"] == "remove"
    assert saved.json()["sponsorblock_categories"] == [
        "sponsor",
        "interaction",
        "intro",
    ]  # fixed order, no repeats
    assert saved.json()["custom"]["sponsorblock"] is True
    assert app_client.app.state.defaults.sponsorblock_default() == (
        "remove",
        ("sponsor", "interaction", "intro"),
    )
    reset = boss.patch(
        "/api/settings/defaults", json={"sponsorblock": None, "sponsorblock_categories": None}
    )
    assert reset.json()["sponsorblock"] == "mark"
    assert reset.json()["custom"]["sponsorblock"] is False
    assert app_client.app.state.defaults.sponsorblock_default() == (
        "mark",
        sponsorblock.DEFAULT_CATEGORIES,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"sponsorblock": "cut"},
        {"sponsorblock": "MARK"},
        {"sponsorblock": 1},
        {"sponsorblock_categories": ["sponsor", "nope"]},
        {"sponsorblock_categories": "sponsor"},
        {"sponsorblock_categories": [1]},
    ],
)
def test_a_bad_default_is_refused_and_nothing_changes(app_client, body):
    boss = client_for(app_client, ADMIN)
    refused = boss.patch("/api/settings/defaults", json={"max_height": 720, **body})
    assert refused.status_code == 400
    assert boss.get("/api/settings/defaults").json()["max_height"] == 1080  # all or nothing


def test_no_categories_is_valid_and_looks_for_nothing(app_client, tmp_path):
    boss = client_for(app_client, ADMIN)
    assert (
        boss.patch("/api/settings/defaults", json={"sponsorblock_categories": []}).status_code
        == 200
    )
    mode, categories = app_client.app.state.defaults.sponsorblock_default()
    assert (mode, categories) == ("mark", ())
    assert sponsorblock.plan_for(mode, categories) is None  # no categories = Off


def test_a_user_cannot_change_the_default(app_client):
    alice = make_user(app_client, "alice")
    assert (
        client_for(app_client, alice)
        .patch("/api/settings/defaults", json={"sponsorblock": "off"})
        .status_code
        == 403
    )


def test_a_stored_value_that_is_not_valid_is_ignored(app_client):
    db = app_client.app.state.db
    with db.transaction() as conn:
        conn.execute("INSERT INTO app_state (key, value) VALUES ('default.sponsorblock', 'cut')")
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES ('default.sponsorblock_categories', '[\"x\"]')"
        )
    assert app_client.app.state.defaults.sponsorblock_default() == (
        "mark",
        sponsorblock.DEFAULT_CATEGORIES,
    )
    with db.transaction() as conn:
        conn.execute(
            "UPDATE app_state SET value = 'not json' WHERE key = 'default.sponsorblock_categories'"
        )
    assert (
        app_client.app.state.defaults.sponsorblock_default()[1] == sponsorblock.DEFAULT_CATEGORIES
    )


# --- the options the dialog reads ---------------------------------------------------------------------


def test_the_options_say_what_a_download_without_a_choice_does(app_client):
    boss = client_for(app_client, ADMIN)
    assert boss.get("/api/youtube/options").json()["sponsorblock"] == {
        "mode": "mark",
        "choices": ["off", "mark", "remove"],
    }
    boss.patch("/api/settings/defaults", json={"sponsorblock": "off"})
    assert boss.get("/api/youtube/options").json()["sponsorblock"]["mode"] == "off"


# --- a subscription -----------------------------------------------------------------------------------


def make_subscription(client, user):
    created = client_for(client, user).post("/api/subscriptions", json={"channel": "@kurzgesagt"})
    assert created.status_code == 201
    assert created.json()["sponsorblock"] is None  # follows the server default
    return created.json()["id"]


def test_a_subscription_gets_its_own_mode_and_can_follow_the_default_again(app_client):
    alice = make_user(app_client, "alice")
    browser = client_for(app_client, alice)
    sub_id = make_subscription(app_client, alice)
    saved = browser.patch(f"/api/subscriptions/{sub_id}", json={"sponsorblock": "remove"})
    assert saved.status_code == 200
    assert saved.json()["sponsorblock"] == "remove"
    assert subscriptions.get(app_client.app.state.db, sub_id).sponsorblock == "remove"
    assert browser.get("/api/subscriptions").json()["subscriptions"][0]["sponsorblock"] == "remove"
    both = browser.patch(
        f"/api/subscriptions/{sub_id}", json={"sponsorblock": "off", "max_height": 720}
    )
    assert (both.json()["sponsorblock"], both.json()["max_height"]) == ("off", 720)
    cleared = browser.patch(f"/api/subscriptions/{sub_id}", json={"sponsorblock": None})
    assert cleared.json()["sponsorblock"] is None
    assert cleared.json()["max_height"] == 720  # the other settings stay


@pytest.mark.parametrize("value", ["cut", "MARK", "", 1, True, ["mark"]])
def test_a_bad_subscription_mode_is_a_400(app_client, value):
    alice = make_user(app_client, "alice")
    sub_id = make_subscription(app_client, alice)
    response = client_for(app_client, alice).patch(
        f"/api/subscriptions/{sub_id}", json={"sponsorblock": value}
    )
    assert response.status_code == 400
    assert subscriptions.get(app_client.app.state.db, sub_id).sponsorblock is None


def test_a_subscription_mode_needs_the_resolution_right(app_client):
    alice = make_user(app_client, "alice", can_choose=False)
    browser = client_for(app_client, alice)
    sub_id = make_subscription(app_client, alice)
    refused = browser.patch(f"/api/subscriptions/{sub_id}", json={"sponsorblock": "off"})
    assert refused.status_code == 403
    assert subscriptions.get(app_client.app.state.db, sub_id).sponsorblock is None
    accounts.set_resolution_settings(app_client.app.state.db, alice.id, can_set_resolution=True)
    assert (
        browser.patch(f"/api/subscriptions/{sub_id}", json={"sponsorblock": "off"}).status_code
        == 200
    )


def test_a_non_follower_cannot_change_a_subscription_mode(app_client):
    alice = make_user(app_client, "alice")
    bob = make_user(app_client, "bob")
    sub_id = make_subscription(app_client, alice)
    assert (
        client_for(app_client, bob)
        .patch(f"/api/subscriptions/{sub_id}", json={"sponsorblock": "off"})
        .status_code
        == 404
    )


def test_an_empty_or_unknown_patch_still_names_the_fields(app_client):
    alice = make_user(app_client, "alice")
    sub_id = make_subscription(app_client, alice)
    response = client_for(app_client, alice).patch(
        f"/api/subscriptions/{sub_id}", json={"nothing": 1}
    )
    assert response.status_code == 422
    assert "sponsorblock" in response.json()["detail"]


# --- one download -------------------------------------------------------------------------------------


def test_a_download_without_a_choice_stores_none_so_the_default_at_run_time_applies(app_client):
    assert post_download(client_for(app_client, ADMIN), "aaaaaaaaaaa").status_code == 201
    assert "sponsorblock" not in metadata_of(app_client, "aaaaaaaaaaa")


def test_a_download_stores_the_choice(app_client):
    for index, mode in enumerate(("off", "mark", "remove")):
        video = f"bbbbbbbbbb{index}"
        assert (
            post_download(client_for(app_client, ADMIN), video, sponsorblock=mode).status_code
            == 201
        )
        assert metadata_of(app_client, video)["sponsorblock"] == mode


@pytest.mark.parametrize("value", ["cut", "MARK", 1, True, ["off"], ""])
def test_a_bad_download_mode_is_a_400(app_client, value):
    response = post_download(client_for(app_client, ADMIN), "ccccccccccc", sponsorblock=value)
    assert response.status_code == 400
    assert response.json()["detail"] == sponsorblock.DETAIL_MODE


def test_a_user_without_the_right_may_send_only_the_server_default(app_client):
    alice = make_user(app_client, "alice", can_choose=False)
    browser = client_for(app_client, alice)
    refused = post_download(browser, "ddddddddddd", sponsorblock="off")
    assert refused.status_code == 403
    assert sponsorblock.NOT_ALLOWED in refused.json()["detail"]
    same = post_download(
        browser, "eeeeeeeeeee", sponsorblock="mark"
    )  # the server default: changes nothing
    assert same.status_code == 201
    assert "sponsorblock" not in metadata_of(app_client, "eeeeeeeeeee")
    client_for(app_client, ADMIN).patch("/api/settings/defaults", json={"sponsorblock": "off"})
    assert (
        post_download(browser, "fffffffffff", sponsorblock="off").status_code == 201
    )  # now the default
    assert post_download(browser, "ggggggggggg", sponsorblock="mark").status_code == 403


def test_the_for_download_rule_in_isolation():
    rule = sponsorblock.for_download
    assert rule(allowed=True, chosen=None, server_default="mark") is None
    assert rule(allowed=True, chosen="off", server_default="mark") == "off"
    assert rule(allowed=False, chosen=None, server_default="mark") is None
    assert rule(allowed=False, chosen="mark", server_default="mark") is None
    with pytest.raises(sponsorblock.NotAllowed):
        rule(allowed=False, chosen="remove", server_default="mark")


def test_a_podcast_or_music_download_can_choose_too(app_client):
    boss = client_for(app_client, ADMIN)
    response = post_download(
        boss, "hhhhhhhhhhh", target="podcast", audio_only=True, sponsorblock="remove"
    )
    assert response.status_code == 201
    (row,) = app_client.app.state.db.query(
        "SELECT metadata FROM jobs WHERE external_id LIKE 'hhhhhhhhhhh%'"
    )
    meta = json.loads(row["metadata"])
    assert (meta["sponsorblock"], meta["audio_only"], meta["target"]) == ("remove", True, "podcast")


# --- from the settings to the yt-dlp options ----------------------------------------------------------


class Recorder:
    """Stands in for the real yt-dlp: keeps the options of the download."""

    def __init__(self):
        self.options = None

    def __call__(self, url, options):
        self.options = options
        raise RuntimeError("stop here")


def options_for(tmp_path, source, mode=None, audio_only=False):
    recorder = Recorder()
    downloader = YoutubeDownloader(
        proxy="http://gluetun:8888", download=recorder, sponsorblock_source=source, min_free_bytes=0
    )
    ref = SimpleNamespace(video_id="aaaaaaaaaaa", url="https://youtu.be/aaaaaaaaaaa")
    with pytest.raises(Exception, match=r"stop here|download failed"):
        downloader.download(ref, tmp_path / "w", audio_only=audio_only, sponsorblock=mode)
    return recorder.options


def test_the_server_default_reaches_the_options_when_the_job_has_no_mode(tmp_path):
    options = options_for(tmp_path, lambda: ("mark", ("sponsor", "selfpromo")))
    assert options["_sponsorblock"] == {
        "mode": "mark",
        "categories": ["sponsor", "selfpromo"],
        "api": sponsorblock.API,
    }
    assert options["proxy"] == "http://gluetun:8888"


def test_the_jobs_own_mode_wins_over_the_server_default_and_the_categories_stay_the_servers(
    tmp_path,
):
    source = lambda: ("mark", ("sponsor", "intro"))  # noqa: E731
    assert options_for(tmp_path, source, mode="remove")["_sponsorblock"]["mode"] == "remove"
    assert options_for(tmp_path, source, mode="remove")["_sponsorblock"]["categories"] == [
        "sponsor",
        "intro",
    ]
    assert "_sponsorblock" not in options_for(tmp_path, source, mode="off")
    assert "_sponsorblock" not in options_for(tmp_path, lambda: ("off", ("sponsor",)))
    assert (
        options_for(tmp_path, lambda: ("off", ("sponsor",)), mode="mark")["_sponsorblock"]["mode"]
        == "mark"
    )


def test_no_categories_and_no_source_mean_nothing_is_asked(tmp_path):
    assert "_sponsorblock" not in options_for(tmp_path, lambda: ("mark", ()))
    assert "_sponsorblock" not in options_for(tmp_path, None)  # a downloader of a test: Off


def test_audio_downloads_get_the_same_plan(tmp_path):
    options = options_for(tmp_path, lambda: ("remove", ("sponsor",)), audio_only=True)
    assert options["_sponsorblock"]["mode"] == "remove"
    assert options["postprocessors"][-1]["key"] == "FFmpegExtractAudio"


def test_the_app_wires_the_server_default_into_its_downloader(app_client):
    downloader = app_client.app.state.youtube_worker.downloader
    assert downloader._sponsorblock_plan(None) == sponsorblock.Plan(
        "mark", sponsorblock.DEFAULT_CATEGORIES
    )
    client_for(app_client, ADMIN).patch("/api/settings/defaults", json={"sponsorblock": "off"})
    assert (
        downloader._sponsorblock_plan(None) is None
    )  # an admin's change applies at once, no restart
    assert downloader._sponsorblock_plan("remove") == sponsorblock.Plan(
        "remove", sponsorblock.DEFAULT_CATEGORIES
    )


def test_a_job_mode_reaches_the_downloader_only_when_it_has_one():
    from ytp.youtube_jobs import (
        YoutubeWorker,  # noqa: F401  (the call site is pinned by the next test)
    )

    meta = YoutubeJobMetadata(video_id="aaaaaaaaaaa", channel="c", title="t", sponsorblock="remove")
    assert json.loads(meta.to_json())["sponsorblock"] == "remove"
    plain = YoutubeJobMetadata(video_id="aaaaaaaaaaa", channel="c", title="t")
    assert "sponsorblock" not in json.loads(plain.to_json())  # a job without one looks as before
    with pytest.raises(ValueError, match="sponsorblock"):
        YoutubeJobMetadata(video_id="aaaaaaaaaaa", channel="c", title="t", sponsorblock="cut")


def test_the_worker_hands_the_jobs_mode_to_the_downloader(tmp_path, app_client):
    db = app_client.app.state.db
    worker = app_client.app.state.youtube_worker
    seen = []

    class Spy:
        def download(self, ref, workdir, progress=None, **kwargs):
            seen.append(kwargs)
            raise DownloadFailed("no download in a test")

    worker.downloader = Spy()
    app_client.app.state.settings.library_path("youtube").mkdir(parents=True, exist_ok=True)
    for index, mode in enumerate((None, "remove")):
        extra = {} if mode is None else {"sponsorblock": mode}
        meta = YoutubeJobMetadata(video_id=f"wwwwwwwwww{index}", channel="c", title="t", **extra)
        jobs.submit_job(db, "youtube", job_external_id(meta.video_id, "video"), meta.to_json())
        job = jobs.claim_next_queued(db, "youtube")
        worker._process(job)
    assert "sponsorblock" not in seen[0]  # the downloader asks the server itself
    assert seen[1]["sponsorblock"] == "remove"


# --- a subscription's value in its jobs ---------------------------------------------------------------


def test_the_poller_puts_the_subscriptions_mode_into_each_job(tmp_path):
    database = poller_database(tmp_path)
    try:
        subscriptions.update_settings(database, 1, {"sponsorblock": "remove"})
        feeds = FakeFeeds()
        feeds.answers[CID] = feed(
            feed_entry("aaaaaaaaaaa", "New one", "2026-11-01T10:00:00+00:00"), channel=CID
        )
        poller = SubscriptionPoller(
            database, feeds, None, poll_minutes=60, now=lambda: NOW, rng=random.Random(1)
        )
        assert poller.run_once().queued == 1
        assert queued_metadata(database)["aaaaaaaaaaa"]["sponsorblock"] == "remove"
    finally:
        database.close()


def test_a_subscription_without_a_mode_leaves_it_to_the_server_default(tmp_path):
    database = poller_database(tmp_path)
    try:
        feeds = FakeFeeds()
        feeds.answers[CID] = feed(
            feed_entry("aaaaaaaaaaa", "New one", "2026-11-01T10:00:00+00:00"), channel=CID
        )
        poller = SubscriptionPoller(
            database, feeds, None, poll_minutes=60, now=lambda: NOW, rng=random.Random(1)
        )
        assert poller.run_once().queued == 1
        assert "sponsorblock" not in queued_metadata(database)["aaaaaaaaaaa"]
    finally:
        database.close()


def test_a_back_catalogue_run_puts_the_subscriptions_mode_into_its_jobs(db):
    s = Setup(db, [entry(1)])
    subscriptions.update_settings(db, s.sub.id, {"sponsorblock": "off"})
    s.start()
    s.manager.tick()
    job = s.job_of(1) or jobs.find_job(db, JOB_TYPE, job_external_id(vid(1), "video"))
    assert YoutubeJobMetadata.model_validate(job.metadata).sponsorblock == "off"
