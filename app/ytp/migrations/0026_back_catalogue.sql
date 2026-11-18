-- Loading a channel's whole back catalogue, throttled (#137).
--
-- One run per channel (`subscription_id` is UNIQUE; a new start replaces a finished or cancelled
-- row). A run holds the list of videos it still has to queue (`backcatalog_videos`), takes a few at
-- a time, and is paused or stopped as a whole. Everything the run does is decided from these rows,
-- so it continues after a restart or an update.
--
-- `jobs.backcatalog_run_id` marks the jobs a run queued: they sort after every other job of their
-- priority, are not claimed while their run is paused or stopped, and download with the
-- back-catalogue rate limit. Additive only (two new tables, one nullable column): the previous
-- release ignores all of it, so it still runs on this schema.
CREATE TABLE backcatalog_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    subscription_id INTEGER NOT NULL UNIQUE REFERENCES subscriptions (id) ON DELETE CASCADE,
    status          TEXT NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'paused', 'done', 'cancelled')),
    -- why it is paused: manual, bot_check, network, disk (NULL while running)
    reason          TEXT,
    -- an automatic pause ends at this time; NULL = it stays paused until someone continues
    paused_until    TEXT,
    total           INTEGER NOT NULL CHECK (total >= 0),
    -- failures in a row that say nothing about the video (network); reset by a finished download
    fail_streak     INTEGER NOT NULL DEFAULT 0,
    started_by      INTEGER,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE backcatalog_videos (
    run_id   INTEGER NOT NULL REFERENCES backcatalog_runs (id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    video_id TEXT NOT NULL,
    title    TEXT NOT NULL DEFAULT '',
    -- todo: not queued yet; queued: has a job; settled: the job ended for good (done or failed)
    state    TEXT NOT NULL DEFAULT 'todo' CHECK (state IN ('todo', 'queued', 'settled')),
    -- downloads tried and lost to a passing failure (bot check, network)
    attempts INTEGER NOT NULL DEFAULT 0,
    job_id   INTEGER,
    PRIMARY KEY (run_id, video_id)
) WITHOUT ROWID;

CREATE INDEX backcatalog_videos_order ON backcatalog_videos (run_id, state, position);

ALTER TABLE jobs ADD COLUMN backcatalog_run_id INTEGER NULL;
CREATE INDEX jobs_backcatalog_run ON jobs (backcatalog_run_id) WHERE backcatalog_run_id IS NOT NULL;
