-- Job types are code, not a CHECK constraint (#123).
--
-- Every new type used to cost a full rebuild of `jobs` (0018, 0021): SQLite cannot change a
-- CHECK in place. `type` is now plain TEXT; `ytp.db.JOB_TYPES` lists the values and
-- `jobs.submit_job` refuses anything else before it reaches the database. The row checks that
-- matter (external_id, JSON metadata, status, priority, queue_position) stay.
--
-- The rebuild also drops `jobs_status_priority` (status, priority DESC, id) for good: every
-- query it served is covered by `jobs_queue_order` (status, priority DESC, queue_position, id),
-- and `jobs` changes status constantly, so the second index only cost writes.
--
-- Nothing else changes: the same columns and rows, the AUTOINCREMENT counter (no id is ever
-- reused) and the two triggers. job_owners/job_dismissals reference the ids that are kept; the
-- migration runner has foreign keys off while this file runs (see ytp/db.py). The status CHECK
-- is the one 0022 (#128) left: `cancelled` included, so cancelled rows survive and stay valid.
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

    CHECK (external_id <> ''),
    CHECK (json_valid(metadata) AND json_type(metadata) = 'object'),
    CHECK (status IN ('queued', 'downloading', 'organizing', 'done', 'failed', 'cancelled')),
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

-- Carry the AUTOINCREMENT counter over, including ids deleted at the top (0018 explains why
-- this needs an INSERT and an UPDATE). The RENAME moves the row to `jobs`.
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
