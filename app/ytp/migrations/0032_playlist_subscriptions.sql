-- Subscribing to a YouTube playlist (#156, fourth part): new videos of the playlist are loaded.
--
-- A subscription is a `playlists` row with `subscribed = 1` (there is exactly one row per playlist
-- id, which also holds its paced runs and its Jellyfin ids), plus who follows it and what the
-- poller has seen. Only additive changes: nullable or defaulted columns on `playlists` and two new
-- tables; the previous release ignores all of it.
--
-- * `subscribed`, `enabled`, `target`, `max_height`, `sponsorblock`: what the subscriber chose
--   (target video or music; music is always audio only). `poll_minutes` / `poll_at` / `poll_errors`
--   / `last_checked` / `last_error`: the poller's schedule and result, as for a channel.
--   `baseline_at`: when the videos that were there at subscribing were noted as known.
-- * `jellyfin_dirty`: the poller saw videos leave or come back, so the Jellyfin step has to look
--   at the collection / playlist once (it clears the flag). Files are never deleted.
-- * `playlist_followers`: who follows (the rule of `podcast_followers`, `mediathek_followers`): the
--   subscription ends, and its memory goes, with the last follower.
-- * `playlist_videos`: what the poller has seen of the playlist, one row per video. A video that
--   is in this table is never queued again by a poll (the "already known" check, which the RSS
--   feed of a channel does not need); `state` is baseline (there at subscribing), queued (the
--   poll made a job) or skipped (a Short, live stream or premiere: `reason`). `absent` is set after
--   `misses` = 2 complete listings in a row without the video (a hiccup or a toggled privacy never
--   counts as "removed from the playlist"); it is cleared when the video is back.

ALTER TABLE playlists ADD COLUMN subscribed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE playlists ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1;
ALTER TABLE playlists ADD COLUMN target TEXT NOT NULL DEFAULT 'video';
ALTER TABLE playlists ADD COLUMN max_height INTEGER;
ALTER TABLE playlists ADD COLUMN sponsorblock TEXT;
ALTER TABLE playlists ADD COLUMN poll_minutes INTEGER;
ALTER TABLE playlists ADD COLUMN poll_at TEXT;
ALTER TABLE playlists ADD COLUMN poll_errors INTEGER NOT NULL DEFAULT 0;
ALTER TABLE playlists ADD COLUMN last_checked TEXT;
ALTER TABLE playlists ADD COLUMN last_error TEXT;
ALTER TABLE playlists ADD COLUMN baseline_at TEXT;
ALTER TABLE playlists ADD COLUMN jellyfin_dirty INTEGER NOT NULL DEFAULT 0;

CREATE TABLE playlist_followers (
    -- `subscription_id` like the other follower tables, so that accounts.follows / followers work
    -- unchanged: it is the id of the `playlists` row
    subscription_id INTEGER NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
    account_id      INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
    PRIMARY KEY (subscription_id, account_id)
);
CREATE INDEX playlist_followers_account ON playlist_followers (account_id);

CREATE TABLE playlist_videos (
    playlist_ref INTEGER NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
    video_id     TEXT NOT NULL,
    position     INTEGER NOT NULL DEFAULT 0,
    state        TEXT NOT NULL CHECK (state IN ('baseline', 'queued', 'skipped')),
    reason       TEXT NOT NULL DEFAULT '',
    absent       INTEGER NOT NULL DEFAULT 0 CHECK (absent IN (0, 1)),
    misses       INTEGER NOT NULL DEFAULT 0 CHECK (misses >= 0),
    first_seen   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (playlist_ref, video_id)
) WITHOUT ROWID;

CREATE INDEX playlists_subscribed ON playlists (subscribed, enabled, last_checked);
