-- A Spotify playlist's tracks in Jellyfin, and a track whose video is known already (#162, part 2).
--
-- `playlist_files` had one row per JOB (job_id was its primary key), so a video that was downloaded
-- once could belong to one playlist only: the same video in a second playlist, or a Spotify track
-- whose video the queue knew, never reached the second playlist in Jellyfin. The key is now what the
-- file is: (playlist, video, target); `job_id` stays as information (which job filed it first) and
-- `position` (new, nullable) is the track's place in a Spotify playlist, which Jellyfin's playlist
-- follows. The rows are copied as they are, the index is made again (the table is rebuilt, the way
-- 0023 did; the runner has foreign keys off while this runs, and nothing references this table).
--
-- * `filed_files`: where every finished video / music file was filed (relative to its library's
--   folder), by video id and target: so a video that is wanted by another playlist later is found
--   without guessing its name. Filled by every download from now on, and from `playlist_files`
--   now for the files that are known.
-- * `playlist_wants`: a playlist that wants a video whose job has not finished yet; the filing of
--   that job adds the file to the playlist and deletes the want.
CREATE TABLE playlist_files_new (
    job_id       INTEGER NOT NULL,
    playlist_ref INTEGER NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
    video_id     TEXT NOT NULL,
    target       TEXT NOT NULL CHECK (target IN ('video', 'music')),
    relpath      TEXT NOT NULL,
    filed_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    synced_at    TEXT,
    position     INTEGER,

    CHECK (relpath <> ''),
    PRIMARY KEY (playlist_ref, video_id, target)
);

INSERT INTO playlist_files_new (job_id, playlist_ref, video_id, target, relpath, filed_at, synced_at)
SELECT job_id, playlist_ref, video_id, target, relpath, filed_at, synced_at FROM playlist_files;

DROP TABLE playlist_files;
ALTER TABLE playlist_files_new RENAME TO playlist_files;
CREATE INDEX playlist_files_pending ON playlist_files (playlist_ref) WHERE synced_at IS NULL;

CREATE TABLE filed_files (
    video_id TEXT NOT NULL,
    target   TEXT NOT NULL CHECK (target IN ('video', 'music')),
    relpath  TEXT NOT NULL CHECK (relpath <> ''),
    job_id   INTEGER,
    filed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (video_id, target)
) WITHOUT ROWID;

INSERT OR IGNORE INTO filed_files (video_id, target, relpath, job_id, filed_at)
SELECT video_id, target, relpath, job_id, filed_at FROM playlist_files;

CREATE TABLE playlist_wants (
    playlist_ref INTEGER NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
    video_id     TEXT NOT NULL,
    target       TEXT NOT NULL CHECK (target IN ('video', 'music')),
    position     INTEGER,
    PRIMARY KEY (playlist_ref, video_id, target)
) WITHOUT ROWID;
