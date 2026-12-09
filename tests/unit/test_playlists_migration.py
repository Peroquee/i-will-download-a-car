"""Migration 0030 (issue #156): the `playlists` table and the rebuild of `backcatalog_runs` that
gives a run a third possible owner. The rebuild must keep every existing run, its videos and the
jobs that carry its id, in every state, for channel and Mediathek runs alike. Tested on a populated
copy of the previous schema."""

from __future__ import annotations

import sqlite3

import pytest

from ytp import db as dbmod

NAME = "0030_playlists.sql"


def populated(tmp_path):
    """A database at migration 0029 with channel and Mediathek runs in every state."""
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version < 30])
    conn.execute("BEGIN IMMEDIATE")
    for n in range(1, 6):
        conn.execute(
            "INSERT INTO subscriptions (id, channel_id, channel_name) VALUES (?, ?, ?)",
            (n, f"UC{n:022d}", f"Kanal {n}"),
        )
    conn.execute(
        "INSERT INTO mediathek_subscriptions (id, topic, topic_key, title) "
        "VALUES (1, 'T', 't', 'T')"
    )
    states = ("running", "paused", "done", "cancelled")
    for n, status in enumerate(states, start=1):
        conn.execute(
            "INSERT INTO backcatalog_runs (id, subscription_id, status, reason, paused_until, "
            "total, fail_streak, started_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                n * 10,
                n,
                status,
                "network" if status == "paused" else None,
                "2026-11-27T00:00:00.000Z" if status == "paused" else None,
                3,
                n,
                7,
            ),
        )
        for position, vstate in enumerate(("todo", "queued", "settled")):
            conn.execute(
                "INSERT INTO backcatalog_videos (run_id, position, video_id, title, state, "
                "attempts, job_id, payload) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    n * 10,
                    position,
                    f"v{n}{position}".ljust(11, "x"),
                    f"T{n}{position}",
                    vstate,
                    position,
                    None,
                    '{"a":1}' if n == 1 else None,
                ),
            )
        conn.execute(
            "INSERT INTO jobs (type, external_id, metadata, backcatalog_run_id, status) "
            "VALUES ('youtube', ?, '{}', ?, ?)",
            (f"job-{n}", n * 10, "queued" if status in ("running", "paused") else "done"),
        )
    conn.execute("INSERT INTO backcatalog_runs (id, mediathek_id, total) VALUES (60, 1, 2)")
    # a run that was deleted: its id was used and must never come back
    conn.execute("INSERT INTO backcatalog_runs (id, subscription_id, total) VALUES (990, 5, 1)")
    conn.execute("DELETE FROM backcatalog_runs WHERE id = 990")
    conn.execute("COMMIT")
    return conn, migrations


def rows(conn, table, order):
    return [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY {order}")]


def test_the_rebuild_keeps_every_run_video_and_job_in_every_state(tmp_path):
    conn, migrations = populated(tmp_path)
    runs_before = rows(conn, "backcatalog_runs", "id")
    videos_before = rows(conn, "backcatalog_videos", "run_id, position")
    jobs_before = rows(conn, "jobs", "id")
    assert len(runs_before) == 5
    assert len(videos_before) == 12
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 30]) == [NAME]
    runs_after = rows(conn, "backcatalog_runs", "id")
    columns = [c["name"] for c in conn.execute("PRAGMA table_info(backcatalog_runs)")]
    assert "playlist_ref" in columns
    keep = [i for i, c in enumerate(columns) if c != "playlist_ref"]
    assert [tuple(row[i] for i in keep) for row in runs_after] == runs_before
    assert all(row[columns.index("playlist_ref")] is None for row in runs_after)
    assert rows(conn, "backcatalog_videos", "run_id, position") == videos_before
    assert rows(conn, "jobs", "id") == jobs_before
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_run_ids_are_never_reused_the_counter_is_carried_over(tmp_path):
    conn, migrations = populated(tmp_path)
    assert (
        conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'backcatalog_runs'").fetchone()[
            0
        ]
        == 990
    )
    dbmod.migrate(conn, migrations)
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    conn.execute("INSERT INTO backcatalog_runs (playlist_ref, total) VALUES (1, 1)")
    assert conn.execute("SELECT MAX(id) FROM backcatalog_runs").fetchone()[0] == 991


def test_a_run_belongs_to_exactly_one_owner(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO backcatalog_runs (total) VALUES (1)")  # none
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO backcatalog_runs (subscription_id, playlist_ref, total) VALUES (5, 1, 1)"
        )  # a channel and a playlist
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO backcatalog_runs (mediathek_id, playlist_ref, total) VALUES (1, 1, 1)"
        )  # a programme and a playlist
    conn.execute("INSERT INTO backcatalog_runs (playlist_ref, total) VALUES (1, 4)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO backcatalog_runs (playlist_ref, total) VALUES (1, 1)")  # one each


def test_a_playlist_run_goes_with_its_playlist_like_the_others_do(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    conn.execute("INSERT INTO backcatalog_runs (id, playlist_ref, total) VALUES (500, 1, 2)")
    conn.execute(
        "INSERT INTO backcatalog_videos (run_id, position, video_id, title, payload) "
        "VALUES (500, 0, 'a', 'A', '{}')"
    )
    conn.execute("DELETE FROM playlists WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_runs WHERE id = 500").fetchone()[0] == 0
    assert (
        conn.execute("SELECT COUNT(*) FROM backcatalog_videos WHERE run_id = 500").fetchone()[0]
        == 0
    )
    conn.execute("DELETE FROM subscriptions WHERE id = 1")  # a channel's run still cascades
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_runs WHERE id = 10").fetchone()[0] == 0
    conn.execute("DELETE FROM mediathek_subscriptions WHERE id = 1")  # and a programme's
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_runs WHERE id = 60").fetchone()[0] == 0


def test_the_old_release_still_runs_on_the_new_schema(tmp_path):
    """The rollback rule (docs/autodeploy.md): the previous release's statements keep working."""
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("DELETE FROM backcatalog_runs WHERE subscription_id = 3")
    conn.execute(
        "INSERT INTO backcatalog_runs (subscription_id, total, started_by) VALUES (3, 5, 1)"
    )
    row = conn.execute("SELECT * FROM backcatalog_runs WHERE subscription_id = 3").fetchone()
    assert (row["status"], row["total"]) == ("running", 5)
    conn.execute(
        "INSERT INTO backcatalog_runs (mediathek_id, total) VALUES (1, 1) "
        "ON CONFLICT (mediathek_id) DO NOTHING"
    )


def test_the_playlists_table_has_the_rules_the_code_relies_on(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    with pytest.raises(sqlite3.IntegrityError):  # one row per playlist id
        conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'X')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('', 'X')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLbbbbbbbbbbbb', '')")
    row = conn.execute("SELECT * FROM playlists WHERE id = 1").fetchone()
    assert (row["owner_name"], bool(row["created_at"])) == ("", True)


# --- 0031: the Jellyfin ids of a playlist and the files that came from it ------------------------


def test_0031_adds_two_nullable_columns_and_a_table_and_keeps_every_row(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, [m for m in migrations if m.version <= 30])
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    before = rows(conn, "playlists", "id")
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 31]) == [
        "0031_playlist_jellyfin.sql"
    ]
    after = rows(conn, "playlists", "id")
    assert [row[:5] for row in after] == before
    assert all(row[5:] == (None, None) for row in after)
    columns = [c["name"] for c in conn.execute("PRAGMA table_info(playlists)")]
    assert columns[-2:] == ["jellyfin_collection", "jellyfin_playlist"]


def test_playlist_files_have_the_rules_the_code_relies_on(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    insert = (
        "INSERT INTO playlist_files (job_id, playlist_ref, video_id, target, relpath) "
        "VALUES (?, 1, ?, ?, ?)"
    )
    conn.execute(insert, (1, "aaaaaaaaaaa", "video", "C/a.mp4"))
    with pytest.raises(sqlite3.IntegrityError):  # one row per video and kind of a playlist
        conn.execute(insert, (2, "aaaaaaaaaaa", "video", "C/b.mp4"))
    conn.execute(insert, (3, "aaaaaaaaaaa", "music", "A/B/t.m4a"))  # the track is another file
    for bad in (("podcast", "C/a.mp4"), ("video", "")):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, (9, "bbbbbbbbbbb", *bad))
    row = conn.execute("SELECT * FROM playlist_files WHERE job_id = 1").fetchone()
    assert (row["synced_at"], bool(row["filed_at"])) == (None, True)
    conn.execute("DELETE FROM playlists")
    assert conn.execute("SELECT COUNT(*) FROM playlist_files").fetchone()[0] == 0


def test_the_release_before_0031_still_runs_on_the_new_schema(tmp_path):
    """Additive only: the previous release's statements for `playlists` keep working."""
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute(
        "INSERT INTO playlists (playlist_id, title, owner_name) VALUES ('PLx12345678901', 'T', 'O')"
    )
    row = conn.execute(
        "SELECT id, playlist_id, title, owner_name, created_at FROM playlists"
    ).fetchone()
    assert row["title"] == "T"


# --- 0032: subscribing to a playlist -------------------------------------------------------------


def test_0032_keeps_every_playlist_and_gives_it_the_defaults_of_a_non_subscription(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, [m for m in migrations if m.version <= 31])
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    conn.execute(
        "INSERT INTO playlist_files (job_id, playlist_ref, video_id, target, relpath) "
        "VALUES (1, 1, 'aaaaaaaaaaa', 'video', 'C/a.mp4')"
    )
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 32]) == [
        "0032_playlist_subscriptions.sql"
    ]
    row = conn.execute("SELECT * FROM playlists WHERE id = 1").fetchone()
    assert (row["title"], row["subscribed"], row["enabled"], row["target"]) == (
        "Liste", 0, 1, "video",
    )  # fmt: skip
    assert (row["max_height"], row["poll_errors"], row["last_checked"], row["jellyfin_dirty"]) == (
        None, 0, None, 0,
    )  # fmt: skip
    assert conn.execute("SELECT COUNT(*) FROM playlist_files").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_the_follower_and_video_tables_have_the_rules_the_code_relies_on(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT INTO accounts (id, username, password_hash, role) VALUES (7, 'alice', 'x', 'user')"
    )
    conn.execute("INSERT INTO playlists (playlist_id, title) VALUES ('PLaaaaaaaaaaaa', 'Liste')")
    conn.execute("INSERT INTO playlist_followers (subscription_id, account_id) VALUES (1, 7)")
    with pytest.raises(sqlite3.IntegrityError):  # a follower once
        conn.execute("INSERT INTO playlist_followers (subscription_id, account_id) VALUES (1, 7)")
    with pytest.raises(sqlite3.IntegrityError):  # of a playlist that exists
        conn.execute("INSERT INTO playlist_followers (subscription_id, account_id) VALUES (99, 7)")
    video = "INSERT INTO playlist_videos (playlist_ref, video_id, state{}) VALUES (1, ?, ?{})"
    conn.execute(video.format("", ""), ("aaaaaaaaaaa", "baseline"))
    with pytest.raises(sqlite3.IntegrityError):  # one row per video
        conn.execute(video.format("", ""), ("aaaaaaaaaaa", "queued"))
    with pytest.raises(sqlite3.IntegrityError):  # the states the poller knows
        conn.execute(video.format("", ""), ("bbbbbbbbbbb", "gone"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(video.format(", misses", ", -1"), ("ccccccccccc", "queued"))
    row = conn.execute("SELECT * FROM playlist_videos").fetchone()
    assert (row["position"], row["absent"], row["misses"], row["reason"]) == (0, 0, 0, "")
    conn.execute("DELETE FROM accounts WHERE id = 7")
    assert conn.execute("SELECT COUNT(*) FROM playlist_followers").fetchone()[0] == 0
    conn.execute("DELETE FROM playlists")
    assert conn.execute("SELECT COUNT(*) FROM playlist_videos").fetchone()[0] == 0


def test_the_release_before_0032_still_runs_on_the_new_schema(tmp_path):
    """Additive only: the previous release's statements for `playlists` and `backcatalog_runs`."""
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute(
        "INSERT INTO playlists (playlist_id, title, owner_name) VALUES ('PLx12345678901', 'T', 'O')"
    )
    conn.execute(
        "UPDATE playlists SET jellyfin_collection = 'c', jellyfin_playlist = 'p' WHERE id = 1"
    )
    row = conn.execute(
        "SELECT id, playlist_id, title, jellyfin_collection FROM playlists"
    ).fetchone()
    assert (row["title"], row["jellyfin_collection"]) == ("T", "c")
