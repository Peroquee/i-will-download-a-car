-- Manual queue order for downloads (issue #85, part B).
--
-- `queue_position` is the place of a queued job in the download queue; the lower the number,
-- the earlier the job is claimed. The priority still wins: `claim_next_queued` orders by
-- priority DESC, then by this position, then by id. NULL means "not ordered yet" and sorts
-- after every explicit position (only old/requeued rows can be NULL; all queued rows below
-- are given a position by this migration, and new jobs always get one).
--
-- Positions are global (one queue), but a non-admin only sees and moves their own jobs; the
-- API keeps the other accounts' jobs in their slots (jobs.move_in_queue).
ALTER TABLE jobs ADD COLUMN queue_position INTEGER NULL
    CHECK (queue_position IS NULL OR queue_position > 0);

-- Existing queued jobs keep their old order (priority first, then age), and the next job
-- appended to the queue gets MAX(position) + 1.
UPDATE jobs
   SET queue_position = (
       SELECT COUNT(*)
         FROM jobs AS other
        WHERE other.status = 'queued'
          AND (other.priority > jobs.priority
               OR (other.priority = jobs.priority AND other.id <= jobs.id))
   )
 WHERE status = 'queued';

-- Queue-picking and the dashboard read this order; the leading status column also serves the
-- lookups that only filter by status.
CREATE INDEX jobs_queue_order
    ON jobs (status, priority DESC, queue_position, id);
