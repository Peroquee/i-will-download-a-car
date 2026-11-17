-- The failure kind of a failed job (#131): what `ytp.youtube.classify` decided, e.g. "members".
-- It is NULL for other job types and for rows written before this migration. Additive.
ALTER TABLE jobs ADD COLUMN failure_kind TEXT;
