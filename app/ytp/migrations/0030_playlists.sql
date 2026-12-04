-- YouTube playlists (#156), the first part: the playlists the system knows, and the paced runs
-- of a big playlist download.
--
-- * `playlists`: one row per playlist id that something refers to. Today a paced one-off
--   download (a run); later its subscription settings (#156 part 4) and the Jellyfin collection
--   or playlist it fills (part 3) hang on the same row, so there is exactly one place per id.
--   Additive: nothing else reads it.
-- * `backcatalog_runs` (#137, rebuilt by 0028) gets a third owner: a run belongs to a channel
--   (`subscription_id`), a Mediathek subscription (`mediathek_id`) or a playlist (`playlist_ref`),
--   exactly one of the three. SQLite cannot relax a CHECK in place, so the table is rebuilt, the
--   same way 0028 did it: every row keeps its id (so `jobs.backcatalog_run_id` and
--   `backcatalog_videos.run_id` stay valid) and the AUTOINCREMENT counter is carried over.
--   The runner (ytp/db.py) switches foreign keys off for the file and checks
--   `PRAGMA foreign_key_check` before COMMIT. TAKE A BACKUP BEFORE THE UPDATE (`make backup`):
--   this is a migration that rewrites a table in use.
-- * A playlist run keeps what it needs to queue each video later in `backcatalog_videos.payload`
--   (the column 0028 added), as JSON: the job's confirmed names and options. Nothing new is
--   needed for that.

CREATE TABLE playlists (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    -- the YouTube playlist id (PL..., UU..., OLAK5uy_...), checked by ytp.playlists.LIST_ID
    playlist_id TEXT NOT NULL UNIQUE,
    title       TEXT NOT NULL,
    -- the playlist's owner as YouTube names it (display only)
    owner_name  TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    CHECK (playlist_id <> ''),
    CHECK (title <> '')
);

CREATE TABLE backcatalog_runs_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    subscription_id INTEGER UNIQUE REFERENCES subscriptions (id) ON DELETE CASCADE,
    mediathek_id    INTEGER UNIQUE REFERENCES mediathek_subscriptions (id) ON DELETE CASCADE,
    playlist_ref    INTEGER UNIQUE REFERENCES playlists (id) ON DELETE CASCADE,
    status          TEXT NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'paused', 'done', 'cancelled')),
    reason          TEXT,
    paused_until    TEXT,
    total           INTEGER NOT NULL CHECK (total >= 0),
    fail_streak     INTEGER NOT NULL DEFAULT 0,
    started_by      INTEGER,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    CHECK ((subscription_id IS NOT NULL) + (mediathek_id IS NOT NULL) + (playlist_ref IS NOT NULL) = 1)
);

INSERT INTO backcatalog_runs_new
    (id, subscription_id, mediathek_id, playlist_ref, status, reason, paused_until, total,
     fail_streak, started_by, created_at, updated_at)
SELECT id, subscription_id, mediathek_id, NULL, status, reason, paused_until, total,
       fail_streak, started_by, created_at, updated_at
FROM backcatalog_runs;

-- The AUTOINCREMENT counter is carried over (see 0018 and 0028): a run id is never handed out
-- twice, so a job that still carries the id of a deleted run is never taken for a live run's job.
INSERT INTO sqlite_sequence (name, seq)
    SELECT 'backcatalog_runs_new', seq FROM sqlite_sequence WHERE name = 'backcatalog_runs'
    AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'backcatalog_runs_new');

UPDATE sqlite_sequence
   SET seq = (SELECT seq FROM sqlite_sequence WHERE name = 'backcatalog_runs')
 WHERE name = 'backcatalog_runs_new'
   AND seq < (SELECT seq FROM sqlite_sequence WHERE name = 'backcatalog_runs');

DROP TABLE backcatalog_runs;
ALTER TABLE backcatalog_runs_new RENAME TO backcatalog_runs;
