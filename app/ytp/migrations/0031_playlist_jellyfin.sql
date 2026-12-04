-- The Jellyfin collection and playlist of a YouTube playlist (#156, third part).
--
-- * `playlists.jellyfin_collection` / `jellyfin_playlist`: the Jellyfin item ids of the BoxSet that
--   holds the playlist's videos and of the shared playlist that holds its music, in Jellyfin's own
--   words. One per playlist and kind; they make "create or update" idempotent (the same playlist
--   id updates, it never duplicates). Two nullable columns: additive.
-- * `playlist_files`: a finished download that came from a playlist: which job, which playlist,
--   which file (relative to the library folder). The Jellyfin step finds the item by this path
--   after the library scan and fills `synced_at` once the item is in the collection / playlist;
--   an item Jellyfin has not scanned yet stays pending and is tried again at the next run.
--   A new table: additive; the previous release ignores it.

ALTER TABLE playlists ADD COLUMN jellyfin_collection TEXT;
ALTER TABLE playlists ADD COLUMN jellyfin_playlist TEXT;

CREATE TABLE playlist_files (
    job_id       INTEGER PRIMARY KEY,
    playlist_ref INTEGER NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
    video_id     TEXT NOT NULL,
    -- video: a file of the YouTube library (a collection); music: a track of the music library
    target       TEXT NOT NULL CHECK (target IN ('video', 'music')),
    -- relative to the library's folder (MEDIA_DIR_YOUTUBE / MEDIA_DIR_MUSIC)
    relpath      TEXT NOT NULL,
    filed_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    synced_at    TEXT,

    CHECK (relpath <> ''),
    UNIQUE (playlist_ref, video_id, target)
);

CREATE INDEX playlist_files_pending ON playlist_files (playlist_ref) WHERE synced_at IS NULL;
