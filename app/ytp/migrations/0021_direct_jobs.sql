-- Direct downloads from the search page (issue #91, overview #86): jobs.type may now also be
-- 'direct' (one file fetched over HTTPS by the DirectWorker; external_id is `<source>:<item_id>`).
--
-- SQLite cannot change a CHECK constraint in place, so the table is rebuilt exactly as 0018 did:
-- the same columns (including `queue_position` from 0020, #85), every row with its id, the
-- AUTOINCREMENT counter, the four indexes and the two triggers. Nothing is dropped or narrowed; only the list of allowed types grows, which is
-- what "additive only" means for a CHECK constraint. job_owners and job_dismissals reference
-- jobs (id) and the ids are kept, so their rows stay valid (foreign keys are enforced per
-- connection and the runner keeps them off during a migration, as in 0018).
CREATE TABLE jobs_new (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    type        TEXT NOT NULL,
    external_id TEXT NOT NULL,
    metadata    TEXT NOT NULL DEFAULT '{}',
    status      TEXT NOT NULL DEFAULT 'queued',
    error       TEXT,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    source      TEXT,
    progress_bytes INTEGER,
    progress_at TEXT,
    priority    INTEGER NOT NULL DEFAULT 0,
    note        TEXT,
    queue_position INTEGER NULL CHECK (queue_position IS NULL OR queue_position > 0),

    CHECK (type IN ('magnet', 'youtube', 'podcast', 'direct')),
    CHECK (external_id <> ''),
    CHECK (json_valid(metadata) AND json_type(metadata) = 'object'),
    CHECK (status IN ('queued', 'downloading', 'organizing', 'done', 'failed')),
    CHECK (priority IN (0, 1))
);

INSERT INTO jobs_new (
    id, type, external_id, metadata, status, error, created_at, updated_at, source,
    progress_bytes, progress_at, priority, note, queue_position
)
SELECT
    id, type, external_id, metadata, status, error, created_at, updated_at, source,
    progress_bytes, progress_at, priority, note, queue_position
FROM jobs;

INSERT INTO sqlite_sequence (name, seq)
    SELECT 'jobs_new', seq FROM sqlite_sequence WHERE name = 'jobs'
    AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'jobs_new');

UPDATE sqlite_sequence
   SET seq = (SELECT seq FROM sqlite_sequence WHERE name = 'jobs')
 WHERE name = 'jobs_new'
   AND seq < (SELECT seq FROM sqlite_sequence WHERE name = 'jobs');

DROP TABLE jobs;  -- drops the old indexes and the two triggers that were ON jobs
ALTER TABLE jobs_new RENAME TO jobs;

CREATE UNIQUE INDEX jobs_type_external_id ON jobs (type, external_id);
CREATE INDEX jobs_status_priority ON jobs (status, priority DESC, id);
CREATE INDEX jobs_status_updated_at ON jobs (status, updated_at);
CREATE INDEX jobs_queue_order ON jobs (status, priority DESC, queue_position, id);

CREATE TRIGGER jobs_touch_updated_at
AFTER UPDATE ON jobs
FOR EACH ROW
WHEN NEW.updated_at = OLD.updated_at
BEGIN
    UPDATE jobs SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = NEW.id;
END;

CREATE TRIGGER job_dismissals_cleared AFTER UPDATE OF status ON jobs
WHEN NEW.status <> 'failed'
BEGIN
    DELETE FROM job_dismissals WHERE job_id = NEW.id;
END;
