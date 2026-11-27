# ruff: noqa: E501
"""Migration 0028 (issue #154): the Mediathek tables and the rebuild of `backcatalog_runs`.

The rebuild must keep every existing run, its videos and the jobs that carry its id, in every
state. Tested on a populated copy of the previous schema."""

from __future__ import annotations

import sqlite3

import pytest

from ytp import db as dbmod

NAME = "0028_mediathek_subscriptions.sql"


def populated(tmp_path):
    """A database at migration 0027 with runs in every state, their videos and jobs."""
    conn = dbmod.connect(tmp_path / "app.db")
    migrations = dbmod.load_migrations()
    dbmod.migrate(conn, [m for m in migrations if m.version < 28])
    conn.execute("BEGIN IMMEDIATE")
    for n in range(1, 6):
        conn.execute(
            "INSERT INTO subscriptions (id, channel_id, channel_name) VALUES (?, ?, ?)",
            (n, f"UC{n:022d}", f"Kanal {n}"),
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
                "attempts, job_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    n * 10,
                    position,
                    f"v{n}{position}".ljust(11, "x"),
                    f"T{n}{position}",
                    vstate,
                    position,
                    None,
                ),
            )
        conn.execute(
            "INSERT INTO jobs (type, external_id, metadata, backcatalog_run_id, status) "
            "VALUES ('youtube', ?, '{}', ?, ?)",
            (f"job-{n}", n * 10, "queued" if status in ("running", "paused") else "done"),
        )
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
    assert len(runs_before) == 4
    assert len(videos_before) == 12
    assert dbmod.migrate(conn, [m for m in migrations if m.version <= 28]) == [
        NAME
    ]  # later ones: their own tests
    # same ids, same values: the new column mediathek_id is NULL, the rest is untouched
    runs_after = rows(conn, "backcatalog_runs", "id")
    columns = [c["name"] for c in conn.execute("PRAGMA table_info(backcatalog_runs)")]
    assert "mediathek_id" in columns
    keep = [i for i, c in enumerate(columns) if c != "mediathek_id"]
    assert [tuple(row[i] for i in keep) for row in runs_after] == runs_before
    assert all(row[columns.index("mediathek_id")] is None for row in runs_after)
    videos_after = rows(conn, "backcatalog_videos", "run_id, position")
    assert [row[:-1] for row in videos_after] == videos_before  # payload is the new last column
    assert all(row[-1] is None for row in videos_after)
    assert rows(conn, "jobs", "id") == jobs_before
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_run_ids_are_never_reused_the_counter_is_carried_over(tmp_path):
    conn, migrations = populated(tmp_path)
    before = conn.execute(
        "SELECT seq FROM sqlite_sequence WHERE name = 'backcatalog_runs'"
    ).fetchone()[0]
    assert before == 990
    dbmod.migrate(conn, migrations)
    conn.execute(
        "INSERT INTO mediathek_subscriptions (topic, topic_key, title) VALUES ('T', 't', 'T')"
    )
    conn.execute("INSERT INTO backcatalog_runs (mediathek_id, total) VALUES (1, 1)")
    assert conn.execute("SELECT MAX(id) FROM backcatalog_runs").fetchone()[0] == 991


def test_a_run_belongs_to_exactly_one_kind_of_subscription(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute(
        "INSERT INTO mediathek_subscriptions (topic, topic_key, title) VALUES ('T', 't', 'T')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO backcatalog_runs (total) VALUES (1)")  # neither
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO backcatalog_runs (subscription_id, mediathek_id, total) VALUES (1, 1, 1)"
        )  # both (also: subscription 1 already has a run)
    conn.execute("INSERT INTO backcatalog_runs (mediathek_id, total) VALUES (1, 1)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO backcatalog_runs (mediathek_id, total) VALUES (1, 1)"
        )  # one per programme


def test_a_run_goes_with_its_mediathek_subscription_like_a_channels_does(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT INTO mediathek_subscriptions (topic, topic_key, title) VALUES ('T', 't', 'T')"
    )
    conn.execute("INSERT INTO backcatalog_runs (id, mediathek_id, total) VALUES (500, 1, 2)")
    conn.execute(
        "INSERT INTO backcatalog_videos (run_id, position, video_id, title, payload) "
        "VALUES (500, 0, 'a', 'A', '{}')"
    )
    conn.execute("DELETE FROM mediathek_subscriptions WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_runs WHERE id = 500").fetchone()[0] == 0
    assert (
        conn.execute("SELECT COUNT(*) FROM backcatalog_videos WHERE run_id = 500").fetchone()[0]
        == 0
    )
    conn.execute("DELETE FROM subscriptions WHERE id = 1")  # a channel's run still cascades
    assert conn.execute("SELECT COUNT(*) FROM backcatalog_runs WHERE id = 10").fetchone()[0] == 0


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
        "INSERT INTO backcatalog_videos (run_id, position, video_id, title) VALUES (?, 0, 'x', 'X')",
        (row["id"],),
    )


def test_the_new_tables_have_the_rules_the_code_relies_on(tmp_path):
    conn, migrations = populated(tmp_path)
    dbmod.migrate(conn, migrations)
    conn.execute("PRAGMA foreign_keys = ON")
    insert = (
        "INSERT INTO mediathek_subscriptions (topic, topic_key, title{}) VALUES ('T', 'k', 'T'{})"
    )
    conn.execute(insert.format("", ""))
    with pytest.raises(sqlite3.IntegrityError):  # one subscription per programme and broadcaster
        conn.execute(insert.format("", ""))
    conn.execute(
        insert.replace("'k'", "'k2'").format(", broadcaster, broadcaster_key", ", 'ARD', 'ard'")
    )
    for column, value in (("quality", "'ultra'"), ("min_minutes", "-1"), ("poll_minutes", "30"),
                          ("poll_at", "'6:00'"), ("skip_words", "'{}'"), ("enabled", "2")):  # fmt: skip
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                f"INSERT INTO mediathek_subscriptions (topic, topic_key, title, {column}) "
                f"VALUES ('T', 'z{column}', 'T', {value})"
            )
    row = conn.execute("SELECT * FROM mediathek_subscriptions WHERE id = 1").fetchone()
    assert (row["min_minutes"], row["quality"], row["enabled"], row["skip_words"]) == (
        10,
        "hd",
        1,
        "[]",
    )
    episode = (
        "INSERT INTO mediathek_episodes (subscription_id, api_id, state, season, episode) "
        "VALUES (1, ?, ?, ?, ?)"
    )
    conn.execute(episode, ("a", "queued", 2026, 412))
    with pytest.raises(sqlite3.IntegrityError):  # a number is handed out once
        conn.execute(episode, ("b", "queued", 2026, 412))
    with pytest.raises(sqlite3.IntegrityError):  # season and episode come together
        conn.execute(episode, ("c", "queued", 2026, None))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(episode, ("d", "unknown", None, None))
    conn.execute("DELETE FROM mediathek_subscriptions WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM mediathek_episodes").fetchone()[0] == 0


def test_the_migration_is_in_the_documented_exceptions_and_rebuilds_only_one_table():
    from pathlib import Path

    sql = (Path(dbmod.__file__).parent / "migrations" / NAME).read_text(encoding="utf-8").upper()
    code = "\n".join(line.split("--")[0] for line in sql.splitlines())
    assert code.count("DROP TABLE") == 1
    assert "DROP TABLE BACKCATALOG_RUNS;" in code
    assert "DELETE FROM" not in code
    assert "ALTER TABLE JOBS" not in code
    assert "DROP TABLE JOBS" not in code
