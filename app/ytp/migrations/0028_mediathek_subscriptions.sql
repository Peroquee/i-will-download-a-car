-- Subscriptions to a Mediathek programme (#154): a programme (`topic`) of the public broadcasters'
-- media libraries, optionally one broadcaster, whose new episodes are queued as series episodes.
--
-- Three new tables, a table REBUILD (`backcatalog_runs`) and one new nullable column:
--
-- * `mediathek_subscriptions`: the programme, the filters, the quality, the schedule. Its own
--   table, like the podcasts (#34): the YouTube `subscriptions` table is shaped by channels
--   (channel id, logo, channel images) and is read in many places.
-- * `mediathek_followers`: who follows it (the same rule as `podcast_followers`).
-- * `mediathek_episodes`: what a subscription has seen. It is the duplicate memory (the same
--   episode comes again as an audio-description version, a repeat, another id), the memory of the
--   numbers it handed out (an assigned season/episode never changes), and the count of episodes
--   that are no longer available. The baseline of "only new" is stored here too (state
--   'skipped', reason 'before'), so nothing that was already there is ever downloaded by a poll.
-- * `backcatalog_runs` (#137) was tied to a YouTube channel (`subscription_id NOT NULL UNIQUE
--   REFERENCES subscriptions`). A run now belongs to a channel OR to a Mediathek subscription
--   (`mediathek_id`), exactly one of the two. SQLite cannot relax a NOT NULL or add a foreign key
--   to an existing table, so the table is rebuilt: every row keeps its id, so `jobs.backcatalog_run_id`
--   and `backcatalog_videos.run_id` stay valid. The runner (ytp/db.py) switches foreign keys off
--   for the file and checks `PRAGMA foreign_key_check` before COMMIT. TAKE A BACKUP BEFORE THE
--   UPDATE (`make backup`): this is the one migration that rewrites a table in use.
-- * `backcatalog_videos.payload`: a run over Mediathek items must keep what it needs to queue an
--   item later (the API has no lookup by id), as JSON; NULL for YouTube videos.

CREATE TABLE mediathek_subscriptions (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    topic                  TEXT NOT NULL,
    topic_key              TEXT NOT NULL,
    broadcaster            TEXT NOT NULL DEFAULT '',
    broadcaster_key        TEXT NOT NULL DEFAULT '',
    -- the library folder (Serien/<title>): `topic` through safe_path_component
    title                  TEXT NOT NULL,
    enabled                INTEGER NOT NULL DEFAULT 1,
    min_minutes            INTEGER NOT NULL DEFAULT 10,
    skip_audio_description INTEGER NOT NULL DEFAULT 1,
    skip_sign_language     INTEGER NOT NULL DEFAULT 1,
    skip_extras            INTEGER NOT NULL DEFAULT 1,
    -- extra words to leave out of the titles, as a JSON array of strings
    skip_words             TEXT NOT NULL DEFAULT '[]',
    quality                TEXT NOT NULL DEFAULT 'hd',
    poll_minutes           INTEGER,
    poll_at                TEXT,
    poll_errors            INTEGER NOT NULL DEFAULT 0,
    last_checked           TEXT,
    last_error             TEXT,
    -- the API's hit count at the last complete look: a changed count means "look further"
    last_total             INTEGER,
    -- items broadcast before this (seconds since the epoch) are older than the stored baseline
    -- and never new: set only when the baseline listing was cut short
    floor_ts               INTEGER,
    created_at             TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    CHECK (topic <> ''),
    CHECK (topic_key <> ''),
    CHECK (title <> ''),
    CHECK (enabled IN (0, 1)),
    CHECK (min_minutes BETWEEN 0 AND 600),
    CHECK (skip_audio_description IN (0, 1)),
    CHECK (skip_sign_language IN (0, 1)),
    CHECK (skip_extras IN (0, 1)),
    CHECK (json_valid(skip_words) AND json_type(skip_words) = 'array'),
    CHECK (quality IN ('hd', 'normal', 'low')),
    CHECK (poll_minutes IS NULL OR poll_minutes = 0 OR poll_minutes BETWEEN 60 AND 1440),
    CHECK (poll_at IS NULL OR poll_at = '' OR poll_at GLOB '[0-2][0-9]:[0-5][0-9]')
);

-- one subscription per programme and broadcaster ('' = any broadcaster)
CREATE UNIQUE INDEX mediathek_subscriptions_programme
    ON mediathek_subscriptions (topic_key, broadcaster_key);
CREATE INDEX mediathek_subscriptions_enabled_last_checked
    ON mediathek_subscriptions (enabled, last_checked);

CREATE TABLE mediathek_followers (
    subscription_id INTEGER NOT NULL REFERENCES mediathek_subscriptions (id) ON DELETE CASCADE,
    account_id      INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    PRIMARY KEY (subscription_id, account_id)
);
CREATE INDEX mediathek_followers_account ON mediathek_followers (account_id);

CREATE TABLE mediathek_episodes (
    subscription_id INTEGER NOT NULL REFERENCES mediathek_subscriptions (id) ON DELETE CASCADE,
    api_id          TEXT NOT NULL,
    title           TEXT NOT NULL DEFAULT '',
    -- the title folded for comparison, without "(Audiodeskription)"-like suffixes
    title_key       TEXT NOT NULL DEFAULT '',
    duration_s      INTEGER,
    published       INTEGER,
    -- todo: chosen by a "load all" run, its job is not made yet (known: a poll leaves it alone)
    -- queued: a job was made (it may be done, failed or deleted since: the item stays known)
    -- skipped: judged, not wanted (`reason`: before, audio_description, sign_language, extra,
    --          words, short, duplicate, host, no_url)
    -- gone: not available any more (depublished, or no longer listed when its turn came)
    state           TEXT NOT NULL,
    reason          TEXT NOT NULL DEFAULT '',
    season          INTEGER,
    episode         INTEGER,
    job_id          INTEGER,
    first_seen      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (subscription_id, api_id),

    CHECK (state IN ('todo', 'queued', 'skipped', 'gone')),
    CHECK ((season IS NULL) = (episode IS NULL))
) WITHOUT ROWID;

CREATE INDEX mediathek_episodes_title ON mediathek_episodes (subscription_id, title_key);
-- a (season, episode) is handed out once per subscription
CREATE UNIQUE INDEX mediathek_episodes_number
    ON mediathek_episodes (subscription_id, season, episode) WHERE season IS NOT NULL;

-- The back-catalogue runs of #137, now for a channel OR a Mediathek subscription.
CREATE TABLE backcatalog_runs_new (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    subscription_id INTEGER UNIQUE REFERENCES subscriptions (id) ON DELETE CASCADE,
    mediathek_id    INTEGER UNIQUE REFERENCES mediathek_subscriptions (id) ON DELETE CASCADE,
    status          TEXT NOT NULL DEFAULT 'running'
                    CHECK (status IN ('running', 'paused', 'done', 'cancelled')),
    reason          TEXT,
    paused_until    TEXT,
    total           INTEGER NOT NULL CHECK (total >= 0),
    fail_streak     INTEGER NOT NULL DEFAULT 0,
    started_by      INTEGER,
    created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),

    CHECK ((subscription_id IS NULL) <> (mediathek_id IS NULL))
);

INSERT INTO backcatalog_runs_new
    (id, subscription_id, mediathek_id, status, reason, paused_until, total, fail_streak,
     started_by, created_at, updated_at)
SELECT id, subscription_id, NULL, status, reason, paused_until, total, fail_streak,
       started_by, created_at, updated_at
FROM backcatalog_runs;

-- The AUTOINCREMENT counter is carried over (see 0018): a run id is never handed out twice, so a
-- job that still carries the id of a deleted run is never taken for a live run's job.
INSERT INTO sqlite_sequence (name, seq)
    SELECT 'backcatalog_runs_new', seq FROM sqlite_sequence WHERE name = 'backcatalog_runs'
    AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'backcatalog_runs_new');

UPDATE sqlite_sequence
   SET seq = (SELECT seq FROM sqlite_sequence WHERE name = 'backcatalog_runs')
 WHERE name = 'backcatalog_runs_new'
   AND seq < (SELECT seq FROM sqlite_sequence WHERE name = 'backcatalog_runs');

DROP TABLE backcatalog_runs;
ALTER TABLE backcatalog_runs_new RENAME TO backcatalog_runs;

ALTER TABLE backcatalog_videos ADD COLUMN payload TEXT;
