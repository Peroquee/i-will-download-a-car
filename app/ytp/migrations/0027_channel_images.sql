-- Channel avatar and banner as folder.jpg / backdrop.jpg in the channel's folder (#148).
--
-- One row per channel folder of the YouTube library. `due_at` is when the images are looked at
-- next: a new row is due at once, a success is due again after 30 days, a failed lookup or fetch
-- after 3 days. Kept in the database (not derived from file times) so a failure, a channel
-- without a banner and a hand-placed image all have a state, and a restart loses nothing.
-- Additive only.
CREATE TABLE channel_images (
    folder TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    due_at TEXT NOT NULL,
    last_attempt_at TEXT NULL,
    last_written_at TEXT NULL,
    last_result TEXT NULL
);
CREATE INDEX channel_images_due ON channel_images (due_at);
