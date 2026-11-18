-- Logos of channel and podcast subscriptions (#133).
--
-- A channel's avatar and a podcast's feed image are fetched once and stored under /config/logos/.
-- `logo_fetched_at` is the last attempt: a stored picture is refreshed at most once every 30
-- days, a missing or failed one is tried again after a few hours. Additive only: existing rows
-- keep working without a logo.
ALTER TABLE subscriptions ADD COLUMN logo_fetched_at TEXT NULL;
ALTER TABLE podcast_subscriptions ADD COLUMN logo_fetched_at TEXT NULL;
