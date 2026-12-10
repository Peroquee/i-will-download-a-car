# The app (issue #8)

A small FastAPI service. This first step is the scaffold only: configuration, structured
logging and a health endpoint. The database (#9), the qBittorrent and Jellyfin clients
(#10, #11) and the scheduler (#12) come in later issues.

## Layout

```
app/
  Dockerfile           python:3.12-slim-bookworm, pinned requirements, health check
  requirements.txt     fastapi + uvicorn and everything they pull in, all pinned
  ytp/                 the package: config.py, logging_setup.py, main.py, __main__.py
```

Dependencies are deliberately few: **FastAPI** (the web framework) and **uvicorn** (the server,
without the `[standard]` extras, so nothing is compiled). The settings use a plain dataclass,
not pydantic-settings. The test client (`httpx2`) is only in `requirements-app.txt`.

## Configuration

Read once at startup from environment variables (names as in `.env.example`; compose passes
the app the ones it needs):

| Variable | Meaning | Default |
|---|---|---|
| `MEDIA_DIR_MOVIES`, `_SERIES`, `_AUDIOBOOKS`, `_MUSIC`, `_YOUTUBE` | library folder names relative to `/data` | required |
| `JELLYFIN_URL`, `JELLYFIN_API_KEY` | the external Jellyfin (docs/jellyfin.md) | empty: refreshes disabled, warned in the log |
| `QBIT_URL`, `QBIT_USER`, `QBIT_PASSWORD` | qBittorrent's Web UI (over the bridge: `http://gluetun:8080`) and its login | password empty: downloads disabled, warned in the log |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` | `INFO` |
| `DATA_ROOT`, `CONFIG_DIR` | where the volumes are mounted in the container | `/data`, `/config` |
| `APP_HOST`, `APP_PORT` | listen address inside the container | `0.0.0.0`, `8000` |

A bad value does not start the app: it logs one JSON error listing **every** problem and exits
with code 2, so a wrong `.env` is fixed in one go. The API key is never printed (not in the
settings' repr, the startup summary or any log line: fields named key/token/password/secret/
authorization/cookie are masked).

## Logging

One JSON object per line on stdout (`docker compose logs app`): `ts` (UTC), `level`, `logger`,
`msg`, plus any `extra=` fields. Docker's health-check requests are not logged.

## /health

`GET /health` answers `200 {"status": "ok", ...}` when the app is fine and `503
{"status": "degraded", ...}` when it is not (today: `/data` is not a directory, for example a
detached media volume). The image's `HEALTHCHECK` calls it, so `docker compose ps` shows
`healthy` or `unhealthy`. It deliberately does not call qBittorrent or Jellyfin: both depend on
the VPN, and a check that reached for them would go red whenever the tunnel reconnects.

There is no `/docs`, `/redoc` or `/openapi.json`.

## Reachability

The app is on the default bridge network and **publishes no port**, so it cannot be reached
from outside the host. The reverse proxy with login (#29, [proxy.md](proxy.md)) reaches it as
`http://app:8000` over the bridge, and is the only way in from the LAN: `http://<vm>/`. To
look at it directly, from the VM:

```bash
docker compose exec app python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/health').read().decode())"
```

It runs as `PUID:PGID` (`user:` in compose); the image has no user of its own and writes
nothing at runtime except its database in `/config` (next section).

## qBittorrent client (issue #10)

`ytp.clients.qbittorrent.QbitClient` (standard library only, synchronous; async code calls it
with `asyncio.to_thread`). One instance per app, `app.state.qbit` (`None` when
`QBIT_PASSWORD` is empty). It never contacts qBittorrent at startup.

| Call | What it does |
|---|---|
| `add_magnet(magnet, category)` | validates the link (`ytp.magnet`: one single-line `magnet:?` link with one v1 infohash, no whitespace, so nothing can ride along in the `urls` field) and the category (`movies`, `series`, `audiobooks`, `music`), sends both as form fields with `autoTMM=true`, returns the lower-case infohash |
| `list_torrents(state=None, category=None, hashes=None)` | `Torrent` objects; `state` is a `torrents/info` filter (`downloading`, `completed`, ...), which is broader than its name: `downloading` also lists paused (`stoppedDL`), queued and stalled torrents, so check `Torrent.state` / `.paused` where it matters; `paused`/`stopped` and `resumed`/`running` fall back to each other on 400 (qBittorrent 4 vs 5) |
| `pause_all()` / `resume_torrents(hashes)` | `torrents/stop` / `start`, falling back to `pause` / `resume` on 404 |
| `version()` | proves login and network work |

Failure handling, all as typed exceptions (never a `ConnectionError`):

- `QbitUnavailable`: refused, reset, DNS, timeout (10 s on every call), a 5xx, a garbled answer.
  Expected whenever the VPN is down; the caller degrades and tries again later.
- `QbitAuthError`: no password set, wrong credentials, banned address, or a session that is
  still refused after one re-login. **A refused login is never retried automatically**
  (five failures ban the address for an hour): wrong credentials stay refused until the app is
  restarted with the right ones; after a ban (403) the next attempt waits an hour.
- `QbitRequestError`: qBittorrent answered but refused (a magnet it won't take, an unknown call).
- An expired session (403) is handled inside: log in again once, repeat the call once.
- Bad input (`InvalidMagnet`, an unknown category or state) is a `ValueError` raised before
  anything is sent.

The client sends `Origin`/`Referer` equal to its base URL and a matching `Host`, which is what
qBittorrent's CSRF and host checks need. The password and the session cookie are never logged.

## Magnet endpoint (issue #13)

`POST /api/magnet` (through the proxy, so behind its login):

```bash
curl -u admin http://<vm>/api/magnet -H 'Content-Type: application/json' -d '{
  "magnet": "magnet:?xt=urn:btih:<40 hex or 32 base32>&dn=...",
  "metadata": {"type": "movies", "title": "Big Buck Bunny", "year": 2008}
}'
```

`metadata` is the per-type object of [Job metadata](#job-metadata-issue-14); its `type`
(movies, series, audiobooks, music) is the media type and picks the qBittorrent category. The
link is stripped and validated (`ytp.magnet`); errors are field-level 422s
(`loc: ["body","magnet"]`, `["body","metadata","movies","year"]`, ...).

| Answer | Meaning |
|---|---|
| `201 {"id", "infohash", "type", "status": "queued", "duplicate": false}` | new job, handed to qBittorrent |
| `200 {... "duplicate": true, "can_redownload": bool}` | the infohash is already in the system (any status except `failed`, `cancelled`): the existing job is returned, nothing is added again, its metadata is not changed. For a `done` job `can_redownload` is true: the same body with `"redownload": true` queues it again (see [Download again](#download-again-issue-138)) |
| `422` | invalid link or metadata |
| `503 {"detail", "job_id"}` | qBittorrent unreachable or its login refused (or the database / qBittorrent is not configured; then no job is created) |
| `502 {"detail", "job_id"}` | qBittorrent answered but would not take the torrent |

The job row is written first, keyed by the infohash (the unique index decides duplicates, so two
simultaneous submissions create one job), then qBittorrent is asked. If that fails the job is
marked `failed` with the reason, and **sending the same magnet again retries it** (same job id,
status `queued` again, new metadata, answered `201`). A hex, an upper-case or a base32 form of
the same infohash is the same torrent. The log has the job id and infohash, never the link
(trackers can carry a private passkey).

## Scheduler (issue #12)

APScheduler 3 (`AsyncIOScheduler`) runs inside the app's event loop; `ytp.scheduler.AppScheduler`
starts with the app (once the database is open) and stops with it. Later jobs (the reconciler
#15, the YouTube poller #20, the VPN watchdog #21) are registered through
`AppScheduler.add_interval_job(func, job_id=..., seconds=...)`, which gives every job:

- **no overlap**: `max_instances=1` and `coalesce=True`. A run that is still going when the next
  one is due makes that one be skipped (a warning `job skipped: the previous run is still going`
  is logged) and a backlog of missed runs collapses into one;
- **failure containment**: an exception is logged (`job failed`, with the traceback) and the job
  stays scheduled; other jobs are unaffected;
- **no blocking**: plain functions run in worker threads, coroutine functions on the loop.

Jobs are registered **by the code at every start** (`replace_existing`), not stored in a job
store, so after a restart or an update the schedule is exactly what the code says. State that a
job must keep between runs lives in the database (`app_state`, `jobs`, `subscriptions`). I chose
this over APScheduler's SQLAlchemy job store, which would add SQLAlchemy to the image to store
schedules that the code already defines. "Survives a restart" is shown by the placeholder job:
the **heartbeat** (every 30 s, first run at once) writes `scheduler.last_heartbeat` to
`app_state`; at start the app logs `scheduler started` with the `previous_heartbeat` the last run
left behind.

`/health` has `checks.scheduler`: `ok`, `stalled: no heartbeat for N s` (after three missed
heartbeats, which also catches a stuck event loop; the app turns unhealthy), or
`disabled: no database`. APScheduler's own per-run INFO lines are silenced (a heartbeat would be
5,760 lines a day).

## Jellyfin client (issue #11)

`ytp.clients.jellyfin` (standard library, like the qBittorrent client) talks to the external
Jellyfin at `JELLYFIN_URL` with `JELLYFIN_API_KEY`. The key is sent in the `Authorization:
MediaBrowser Token="..."` header, never in a URL, a log line or an error. Call: `refresh_library()`
(`POST /Library/Refresh`: scan everything, the call that finds NEW files). Errors are typed: `JellyfinUnavailable` (unreachable, timeout, 5xx),
`JellyfinAuthError` (401/403: key missing or revoked), `JellyfinRequestError`.

**Using it:** other code calls `app.state.jellyfin.request_refresh("Filme")` (the library folder
name, as in `MEDIA_DIR_*`; no argument = "somewhere"). That call only notes the request. It never
raises and never waits for Jellyfin, so a refresh problem cannot fail a download job. The folder
name is only logged.

- **Debounce:** the scheduler job `jellyfin-refresh` calls `flush_due()` every 5 s. A batch of
  requests becomes ONE `POST /Library/Refresh`, sent after 30 s of quiet (but at the latest
  300 s after the first request, so a steady trickle is still refreshed).
- **Why the whole library scan, not one library (bug found on the VM):** the per-library call
  `POST /Items/{libraryId}/Refresh?Recursive=true` only re-reads items Jellyfin already knows. On
  Jellyfin 10.11.11 the Podcasts library stayed at 0 items 75 s after it with 21 mp3 files on
  disk; `POST /Library/Refresh` found all 21 within 2 minutes. The scan is incremental, so it is
  cheap for a home library. Alternative if a huge library ever makes it slow:
  `POST /Library/Media/Updated` with the new files' paths (translated from `/data` to
  `/media/jellyfin`, and every caller would have to pass paths). The gated system test
  `tests/system/test_c11_jellyfin_discovery.py` drops a file and waits until Jellyfin lists it.
- **Fail soft:** Jellyfin down or answering 5xx: the batch is kept and retried every 60 s, up to
  5 attempts, then dropped with an error in the log. A revoked key: logged once, batch dropped,
  not retried. No URL or key configured (a startup warning says so): everything is a no-op.
- Pending refreshes live in memory: a restart loses them, and Jellyfin's own library scan finds
  the files later.

## Completion reconciler (issue #15)

The scheduler job `reconcile` (every 30 s, started at once, only when qBittorrent is configured)
keeps the unfinished magnet jobs in step with qBittorrent (`ytp.reconciler.Reconciler`):

```
queued -> downloading -> organizing -> done          any of them -> failed (with a reason)
```

It polls the Web API instead of using qBittorrent's "run on completion" hook (silent-failure
reports; it would run inside gluetun's namespace and need a hole in the VPN firewall).

| qBittorrent says | the job |
|---|---|
| the torrent is there and downloading | `queued` becomes `downloading` |
| finished (`progress` 1.0) and settled | claimed as `organizing`, the organizer runs, then `done` |
| `moving` (leaving the incomplete folder) or `checking*` | wait; the path is not final yet |
| `error` / `missingFiles` | `failed`: "qBittorrent reports the torrent as 'error'" |
| the torrent is gone | `failed`: "no longer in qBittorrent ... send the magnet link again" |
| gone, and the job is `queued` for over 2 min | `failed`: "never reached qBittorrent (the app stopped before adding it)" (the endpoint writes the job before it asks qBittorrent) |

- **Idempotent:** every run starts from what is true now, so a torrent that finished while the
  app was down is organized at the first run; a `done` job is never touched; the claim is a
  conditional UPDATE. The organizer (#16) must tolerate being run again for the same job.
- **Never stuck in `organizing`:** the organizer runs in a `try`; an `OrganizeError` (or any
  other exception) makes the job `failed` with `organizing failed: <reason>`. If the app is killed
  in the middle, the next run finds the leftover `organizing` job (nothing else organizes at the
  start of a run) and organizes it again.
- **qBittorrent away** (the VPN reconnects): nothing changes, no job is failed; the outage and
  the recovery are logged once each. A refused login is logged once and not retried (ban
  protection of the client).
- **Without an organizer** (until #16 sets `app.state.organizer`): finished torrents stay
  `downloading`, with one warning in the log; nothing is lost.
- `app_state` key `reconciler.last_ok` has the time of the last successful run.

### Giving up on a stalled magnet link (issue #40)

A magnet link nobody seeds would sit in qBittorrent forever: either without its file list
(`metaDL`) or stopped at some percentage (`stalledDL`). `MAGNET_STALL_DAYS` (default 7, `0` =
never) is the limit:

- The reconciler stores per job how many bytes the torrent has (`jobs.progress_bytes`) and when
  that last changed (`jobs.progress_at`, migration 0007). **More bytes restart the clock**, so a
  slow download is kept however long it takes. It writes at most every 10 minutes per job.
- When the clock reaches the limit the job becomes `failed` with `no sources for 7 days: the
  torrent never got its file list` (or `... the download stopped at 43 %`). A warning
  `job gave up: no sources` is logged (the alert strip of #38 will show it).
- **The torrent and its unfinished data are removed** from qBittorrent (`torrents/delete` with
  `deleteFiles`), but only if the torrent's location is inside `downloads/`. A finished torrent
  is never looked at, and a torrent in the library is a hardlink made after completion, so library
  files cannot be touched. If qBittorrent refuses the removal, nothing is failed and the next run
  tries again.
- **Only time that could have produced progress counts.** The clock is restarted while the torrent
  is paused (by hand or by the VPN watchdog), queued by qBittorrent, being checked or moved, and
  after a gap of more than 10 minutes between two runs (the app or qBittorrent was away; the
  stored `reconciler.last_ok` time tells the app after a restart).
- **Retry** works as for every failed job (#26): the magnet link is added again and the clock
  starts from zero (the retry clears `progress_*`).

## File organizer (issue #16)

`ytp.organizer.FileOrganizer` is the `organize(job, torrent)` the reconciler (#15) calls for a
finished torrent. It reads the job's metadata (#14), builds the target paths, links the wanted
files into the library folder of the type (`MEDIA_DIR_*` under `/data`) and asks Jellyfin for a
debounced refresh of that library (`request_refresh(<folder>)`, #11).

| type | target |
|---|---|
| movies | `Filme/Title (2008)/Title (2008).mkv`, subtitles next to it keep their language suffix (`Title (2008).de.srt`) |
| movies, `paket` (#84) | every video file on its own: `Filme/Title (Year)/Title (Year).mkv`, the name read from the file name; without a year its cleaned file name; subtitles next to each film come along |
| series | `Serien/Title/Season 03/Title - S03E07.mkv` |
| audiobooks | `Hörbücher/Author/Title/<audio files as they are, disc folders kept>` + `cover.jpg`/`folder.jpg` |
| music | `Musik/Artist/Album/<audio files as they are, disc folders kept>` + cover |
| YouTube video (not a torrent: `youtube_jobs`, #18) | `Youtube/<channel>/<title> [<id>].mp4` + `.jpg` + `.info.json`; the channel folder also gets `folder.jpg` (the channel avatar, Jellyfin's cover) and `backdrop.jpg` (the banner, its background) (#148, [youtube.md](youtube.md#channel-avatar-and-banner-for-jellyfin-148)) |

- **Hardlink, never move.** One file on disk, two names; the torrent keeps seeding from its
  original path, which is never touched. If the two folders are on different filesystems
  (`EXDEV`) the file is copied (via a temporary name) with a warning in the log; any other link
  error is a failure with the system's message, never a silent copy.
- **Series:** a single episode uses the metadata (season and episode) whatever the file is called;
  a **season pack** maps every video by the number in its name: `S03E07`, `s3e7`, `3x07`,
  `S03E07E08` / `S03E07-E09` (written `S03E07-E08`), or `E05`/`Episode 06` with the season from a
  `Season N`/`Staffel N` folder, else from the metadata. A season in the file name wins over the
  metadata (it describes the content). Two files for one episode: the larger is kept. Files
  without an episode number are skipped (with a note in the log); a pack with none at all fails.
- **A film in a series pack (#161):** a video without an episode number that is no sample or
  extra and looks like a film (a year or `movie`/`film` in the name, or at least 1.5 times the
  median episode size) is filed as `Filme/Title (Year)/Title (Year).ext` (subtitles come along)
  instead of failing a multi-season pack or being skipped. Name: the file name; without a year
  TMDb is asked (exact title, one film only, no remake guess) when `TMDB_READ_TOKEN` is set, else
  the cleaned file name. An existing target is never overwritten. The job note says
  `1 movie filed to Filme/...`. Anything else without an episode number behaves as before.
- **Movies:** the largest video file; further videos are treated as extras and not linked.
- **Movie packages (`"paket": true`, #84):** every remaining video file is filed on its own as
  `Filme/Title (Year)/Title (Year).ext`. The title and year come from the file name (the last
  19xx/20xx number; release tags such as `1080p`, `BluRay`, `x265`, `DTS-HD.MA.7.1`, `GERMAN` and a
  trailing `-GROUP` are removed); without a year the cleaned file name is used. Subtitles next
  to a film come along. Samples, trailers, featurettes and other extras are left out by name,
  and a video below 10 % of the largest one is treated as an extra too; two files naming the
  same `Title (Year)` keep the first and note the other. Without `paket` nothing changes.
- **Junk is not linked:** `.nfo`, `.txt`, `.url`, checksums, executables, posters, sample files
  (a `sample` word in the name or a `Sample/` folder), screenshot folders; video types take only
  videos and subtitles, audio types only audio and covers.
- **Repeatable and careful:** a target that already is the same file is fine; a different file
  there is never overwritten (skipped and logged; if nothing at all could be linked the job fails
  with "already exist in the library with other content"). Missing downloads, a missing library
  folder, no video/audio, or invalid stored metadata fail the job with a readable reason.
- **Untrusted file names:** symlinks in the torrent are never followed; the source must be inside
  `downloads/` and every target inside its library folder; every name passes
  `safe_path_component` (names with control characters or over 255 bytes are skipped).
- New folders honour `UMASK` from `.env` (the app applies it at start): 002 keeps them
  group-writable; Jellyfin reads through the "other" bits.

## Database (issue #9)

The app keeps its jobs and YouTube subscriptions in one SQLite file, `/config/app.db`
(`./config/app/app.db` on the host), opened at startup with:

- **WAL mode**, so reads and a write can run at the same time: `Database` keeps one writer
  connection (write transactions serialised by a lock) and a second, `query_only` connection for
  `query()`, so a dashboard poll does not wait while a write transaction is open (#116). A query
  made by the thread that is inside a transaction uses the writer, so it still sees that
  transaction's uncommitted rows. (WAL needs a
  local disk; `/config` is on the VM's own disk, not on the media share.) The files
  `app.db-wal` and `app.db-shm` next to it belong to the database: copy all three, or none,
  and never delete them while the app runs.
- `synchronous=NORMAL`, `foreign_keys=ON`, and a 5 s wait for the write lock instead of an
  instant "database is locked".
- **Migrations**: `app/ytp/migrations/NNNN_name.sql`, applied in order at every start. Each
  file and its bookkeeping row (`schema_migrations`: version, name, SHA-256) are one
  transaction, so a failing migration leaves the database on the previous version. The app
  **refuses to start the database** (and says so) if an applied file was edited afterwards, or
  if the database is from a newer version than the image. To change the schema, add a file;
  never edit one that has shipped.
- **Migrations only add, in one release** (rule since the automatic update, #42, see
  [autodeploy.md](autodeploy.md)): new tables, new nullable or defaulted columns. Dropping or
  renaming happens in a *later* release, once no code uses it, so that the previous version can
  still run on the new schema. A table rebuild (0005) must keep every row and id. A unit test
  fails for `DROP`/`RENAME`/`DELETE FROM` in a new migration; an exception is added to its allow
  list on purpose.

Tables (`0001_initial.sql`): `jobs` (type `magnet`|`youtube`|`podcast`|`direct`, the values in
`ytp.db.JOB_TYPES`, checked by `jobs.submit_job` — not a CHECK since #123, so a new type is one
tuple entry, no table rebuild; `external_id` = infohash or video id, unique per type; `metadata`
is a JSON object; `status` queued, downloading, organizing, done or failed; `error`;
`created_at`, `updated_at` as UTC text, the latter kept current by a
trigger) and `subscriptions` (`channel_id` unique, `channel_name`, `last_checked`,
`last_error`, `enabled`). Python: `ytp.db.Database` (one writer connection with a lock plus a
second `query_only` reader for `query()`; `transaction()` for writes, `query()` for reads), no
ORM.

### The folder must belong to the app user

The app runs as `PUID:PGID` and cannot create or `chown` `/config`. If `./config/app` does not
exist, Docker would create it as `root:root` and the app could not write to it. So:

- `docker-compose.yml` mounts it with `create_host_path: false`: a missing folder is an error at
  `docker compose up`, not a root-owned folder.
- `sudo scripts/host/create-layout.sh` (`make layout`) creates `config/app` owned by
  `PUID:PGID`, mode 2775, and **hands over** an existing one (for example the `root:root` one
  from the first start of the app) to `PUID:PGID`: that folder and `app.db*` only, not
  recursively. It runs as root, so it **refuses** a symlinked `config/app` or `app.db*` and an
  `app.db*` with several hard links, and changes nothing in that case. `check-host.sh --only layout` fails with that hint when the owner is wrong.
- If it is still wrong, the app does not crash-loop: it stays up **degraded**. The log has
  `database unavailable` with the reason and the fix, `/health` answers `503` with
  `"database": "unavailable: ..."`, and Docker shows it `unhealthy`. Fix the folder, then
  `docker compose restart app`.

Fix on the VM that currently has the `root:root` folder:

```bash
sudo scripts/host/create-layout.sh          # shows "fixing config/app" and hands it to PUID:PGID
docker compose up -d app                    # picks up the new image / restarts; app turns healthy
```

## Build and run

```bash
docker compose build app          # builds app/Dockerfile
docker compose up -d app
docker compose ps                 # app: healthy after about 15 seconds
docker compose logs app           # JSON lines
```

For development without Docker: `make venv`, then `cd app && python -m ytp` with the
variables above set.

## The submission form (issue #25)

`GET /` (through the proxy: `http://<vm>/`) is the form: **one text field for a link and a
Continue button** (#140). Continue works out what was pasted and opens the **download dialog** with
only the fields of that kind (docs/design.md, "The download dialog"). Plain HTML, CSS and a few small scripts
from `app/ytp/static/`; **nothing is loaded from another site** (no CDN, no web font; a test
fails if a page file mentions one) and the content security policy allows only this site's own
scripts and styles.

- **Paste detection:** a `magnet:` link switches to the Magnet branch, a YouTube address to the
  YouTube branch; the toggle changes it by hand.
- **YouTube branch:** on paste the page asks `POST /api/youtube/probe` and fills **channel** and
  **title** (editable; if the lookup fails, they can be typed). Submit sends the confirmed names to
  `POST /api/youtube/download`. The thumbnail is deliberately **not shown**: it would be loaded from
  YouTube by the browser on the home connection. Ticking **Subscribe to the channel** also calls
  `POST /api/subscriptions` with the video's address and the confirmed channel name once the
  download is queued (see youtube.md, "Subscriptions"); the result line says whether it worked,
  and a failed subscription never undoes the download.
- **Channel and feed links (#150):** a **channel link** (or `@handle` address) and a **podcast feed
  link** open the popup with all the channel's videos / the feed's episodes as tiles, with
  "Subscribe" at the top (it opens the subscribe options, which are the former subscribe-only dialog).
  A **video link** keeps its dialog and offers "All videos of the channel", which switches to the popup.
  See [search.md](search.md#the-channel-popup-150).
- **Target (issues #35, #36):** a YouTube download can be filed as a *Podcast episode* or as
  *Music* (artist, track, album) instead of a video, optionally *Audio only*; the two name fields
  then mean podcast and episode, or artist and track. The
  *Subscribe* checkbox and the subscription form take the same choice. See
  [youtube.md](youtube.md#as-a-podcast-episode-optionally-audio-only-issue-35).
- **Magnet branch:** a media type (movie, series, audiobook, music) swaps the fields: movie title +
  year; series title + season + episode, or "whole season" (no episode); audiobook author + title;
  music artist + album. Submit sends `POST /api/magnet`.
- **Errors per field:** the server's 422 answers are placed under the right input (the same names
  the API uses), with a short check in the browser first; failures of the services (YouTube not
  reachable, VPN, qBittorrent) appear as a message under the button.
- **German and English** (text in `index.html`, chosen from the browser language, switch at the top
  right, remembered in the browser). Umlauts work everywhere (UTF-8).
- **Mobile:** one column under 520 px, 44 px touch targets, 16 px inputs (phones do not zoom in).
- The **VPN indicator** (issue #28, #61) is a fixed dot at the bottom of the sidebar; a real problem adds a sticky banner, see below.

**Same-origin protection (the note on !20):** the JSON endpoints are state-changing, and the
browser holds the session cookie, so a page on another website could otherwise make it add downloads.
Every POST/PUT/PATCH/DELETE is refused with 403 unless the browser says the request comes from this
site: `Sec-Fetch-Site` must be `same-origin` or `none`, and an `Origin` header must name the same
host and port as `Host` (Caddy passes `Host` through). `Origin: null` is refused. Requests with
neither header are not from a page in a browser (curl, scripts) and are allowed, since they have to
have a session cookie (a login, [accounts.md](accounts.md)) like everything else. The JSON endpoints also need
`Content-Type: application/json`, which a cross-site HTML form cannot send. No CORS headers are sent.
Security headers on every answer: `Content-Security-Policy`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`.

Not part of this form: the how-to guide (#33).

## Podcasts in the form (issue #34)

A third kind, **podcast feed**, is recognised for any web address that is not YouTube. When the
dialog opens the page asks `POST /api/podcasts/probe` and fills the folder name and a list of episodes
(newest first); *Add* sends `POST /api/podcasts/episode` for the chosen episode and/or
`POST /api/podcasts` for the subscription and, with **All episodes**, `POST /api/podcasts/backlog`
(after a question that says how many episodes and how much space, answered by pressing *Add* again),
one request each, and reports the results. The
subscription list shows channels and podcasts together (`GET /api/subscriptions` and
`GET /api/podcasts`). Episode titles come from a stranger's feed: they are set with `textContent`
only (a test fails on `innerHTML`). The API, the file layout and the fetcher's safety rules are in
[podcasts.md](podcasts.md).

## VPN indicator (issue #28, #61)

The state from `GET /api/vpn` (the watchdog's status, see watchdog.md) is a small round dot at the
bottom of the sidebar, left of the language switch. It has a fixed size, so loading the state does
not move the page: green for `ok` and the button red (`#ba1436`) for every other state. The dot,
with the details in its `aria-label` and tooltip, links to `/dashboard#vpn`. It asks every 5 s
while the tab is visible and once when the tab comes back.

A real problem also shows a red banner across the top, sticky while scrolling, with the text and
details:

| View | Indicator | Banner / when |
| --- | --- | --- |
| ok | green | none (watchdog `ok`, egress check not alarming) |
| down | red | "VPN down - downloads paused", "torrents paused" if the watchdog paused them |
| mismatch | red | "WARNING: traffic is not going through the VPN" (egress check #23) |
| blind | red | banner; the watchdog cannot read the VPN state (treated like down) |
| starting, unknown | red | none; the watchdog has not measured yet / does not answer |
| stale | red | none; the label says "Status out of date" |

Anything the page cannot read counts as unknown, never as ok. In the red banner states the tab
title gets a warning sign and the icon turns red (`favicon-alert.svg`), and the banner has
`role="alert"`. No sound or animation. The exit country is the only detail from the egress check
shown; addresses are never sent to the page. The old full-width bar was removed in #61 because it
shifted the layout while its text loaded.

## The "How to" guide (issue #33)

A nav item **"Anleitung" / "How to"** in the main navigation opens a guide for the household:
five illustrated steps (find a magnet link, copy it, paste it and
fill in the fields, watch the job list, find the result in Jellyfin), a part on YouTube videos and
channel subscriptions, and "Where do you find magnet links?" with what such a link looks like and
where the magnet button usually is, plus a notice that only things you are allowed to download
belong here. There is deliberately **no list of places to get torrents** (the owner decided that
the guide must not recommend sources).

- It is a native `<dialog>` opened with `showModal()`: **Esc** and the **Close** button close it
  (so does a click on the dark area), the keyboard focus stays inside while it is open and returns
  to the button afterwards. Each illustration is an inline SVG with a text alternative
  (`aria-label`) in both languages; the words inside the pictures follow the language switch.
- **No external requests and no links:** the pictures are inline, the page loads nothing from other
  sites, and the guide contains no addresses to click (a test checks the dialog for `href`, `src`
  and `http`).
- **The wording** is in `index.html` with the other texts (keys `howto.*`, German first, simple
  words, English next to it).
- The app takes **magnet links only**, not .torrent files; the guide says what a magnet link looks
  like ("starts with `magnet:?xt=urn:btih:`") and that a link starting with `http` is not one.

## Subscription view (issue #27)

Below the job list: **Subscribed channels** and **Podcasts**, in two groups (#56).

- **Add:** one field for an `@handle`, a channel link or the link of one of its videos, and "Also
  take older videos" (0 to 15, default 0 = only videos published after subscribing). It calls
  `POST /api/subscriptions`; a bad address is shown under the field, a failed lookup (YouTube not
  reachable, channel not found) as a message.
- **List:** each channel with when it was last checked (or "never checked") and, in red, the last
  error the poller recorded (for example that the feed could not be fetched because the VPN is
  down). Refreshes every 30 s while the tab is visible and after every action.
- **Check now:** `POST /api/subscriptions/{id}/poll` looks at that channel's feed at once,
  whatever its interval, and queues new videos like the scheduled poll; the row says how many were
  queued (they show up in the job list). It works even when the channel (or the server default) is paused. One
  manual check runs at a time (429 otherwise); a failure answers 502/503 with the reason, which is
  also stored as the channel's last error.
- **Settings (#79):** every row (channel or podcast) has a *Settings* button next to *Check now*
  and *Remove*. It opens a modal window (a native `<dialog>`): focus moves into it, *Esc* and the
  *Close* button close it, focus returns to the *Settings* button, and the page behind does not
  scroll. It holds the resolution (channels only), the **check interval** and the optional
  **check time**; each has a "Server default (...)" choice that shows what the default is right now
  (`GET /api/settings/defaults`), so "follow the server" is explicit. The interval offers
  *Paused*, 15 (podcasts: 30) minutes to 24 h in steps, and "Other value ..." (any whole number
  of minutes in the allowed range, checked before it is sent). The check time is "no start time" or
  a time of day in the server's time zone, shown in the window together with the rule and its
  examples (see [youtube.md](youtube.md#check-interval-and-check-time-79)). *Save* sends
  `PATCH /api/subscriptions/{id}` (or `/api/podcasts/{id}`; a podcast has no resolution); an error
  from the server (or a value the page refuses) is shown **inside** the window, which stays open.
  A subscription is shared: the values apply to everyone who follows it, and only accounts that
  may set the resolution (#65; admins always) can change them: the others see the values
  read-only. The list is rebuilt every 30 s; the window is not part of it, so it is never
  reset while you edit. The row itself shows the resolution and "Checks: every 2 h from 06:00" (or
  "Server default (every 1 h)", "paused").
- **Remove:** two clicks ("Remove", then "Really remove?" for 5 seconds), no dialog. Videos that
  were already downloaded stay.

Ticking "Subscribe to the channel" in the YouTube form (#19) refreshes this list too.

## Job list and retry (issue #26)

Below the form the page lists the jobs, newest first (50 at a time), and refreshes itself every
5 seconds. It stops while the browser tab is hidden and catches up when the tab comes back, so an
open tab on a phone does not keep asking.

Each row shows the name (movie "Title (Year)", series "Title S03E07" or "S03", audiobook
"Author - Title", music "Artist - Album", YouTube "Channel - Title"), the status (queued,
downloading, being filed, done, failed, cancelled), the age, and for a running download a **progress bar**.
Torrent progress comes from qBittorrent (one call, kept for 3 seconds, so several viewers do not
multiply it; if qBittorrent cannot be asked the bar is simply missing, never an error). YouTube
progress is kept in memory by the download worker (it is gone after a restart, and a download that
restarts begins again anyway).

**Failures are never silent.** A failed job has a red bar on the left and shows the reason the app
recorded (qBittorrent unreachable or refusing, yt-dlp's classified message, a missing file, ...;
the reason texts are English, as the logs are). A red banner above the list says how many jobs have
failed, with a button "Failed only" for when they have scrolled out of the 50. A failed job has a
**Try again** button, a finished one **Download again** (below).

- `GET /api/jobs?limit=50&status=failed` returns `{"jobs": [...], "counts": {...}}`; `counts` always
  covers all jobs, whatever the filter. `limit` is clamped to 1-200, an unknown `status` is a 422.
  The answer never contains the magnet link.
- `POST /api/jobs/{id}/retry` works only for a `failed` or `cancelled` job (409 otherwise, 404 if
  unknown). A torrent goes to qBittorrent again; a video goes back into the download queue. If qBittorrent
  refuses or is unreachable the job is `failed` again with the new reason (502/503, as for
  `POST /api/magnet`). The route is covered by the same-origin check like every other POST.
- `counts.failed` leaves out the failed jobs the asking account dismissed, and `counts.dismissed`
  says how many those are (the input page's red "failed: N" line reads `counts.failed`). Every job
  also has `dismissed`. `POST /api/jobs/{id}/dismiss` hides a failed job for the asking account (409
  if it is not failed, 404 if it is unknown or not theirs), `DELETE` on the same path shows it
  again, `POST /api/jobs/dismiss-failed` dismisses every failed job the account can see. Nothing is
  deleted; a retry clears the dismissal. See docs/dashboard.md.

### Download again (issue #138)

A link that belongs to a **finished** (`done`) download is no longer a dead end: the page asks "Already
downloaded. Download again?" and **Yes** queues the same job once more, **No** changes nothing.
Everything that queues a download asks, with one server rule behind it:

- **One path.** `jobs.submit_job(..., redownload=True)` re-queues a `done` job with the UPDATE a retry
  uses (status, error, note, progress and queue position reset; the new request's metadata and
  priority are stored) and answers `requeued`. Only `done` is offered (`jobs.REDOWNLOADABLE`,
  `jobs.can_redownload`); a job that is `queued`, `downloading` or `organizing` stays a plain duplicate
  with or without the flag. `submit.queue_job` adds the asking account as an owner and removes its
  dismissal (the person started it again), for every route.
- **API, the same field on every route.** The first submit of a link that belongs to a done job is
  answered `200 {"duplicate": true, "status": "done", "can_redownload": true}` (magnet, `.torrent` and
  YouTube/direct/podcast-episode from the search, the YouTube and podcast-episode requests of the
  input page); the client repeats the same body with `"redownload": true` and gets `201` with the job.
  Rights are those of submitting that kind. The job list's action is `POST /api/jobs/{id}/redownload`
  (a `done` job: 409 otherwise; **404, never 403**, for a job the account may not see, as for retry
  and cancel). Job rows carry `can_redownload` next to `can_retry`.
- **Never on its own.** The subscription poller, the podcast poller, the back catalogue of a channel
  (#137) and of a podcast keep the default `redownload=False`: a finished video or episode stays a
  duplicate there. Only a person's request re-queues, and it is no longer "back catalogue" work
  (it takes the request's priority, normal unless the request says high).
- **The file is still in the library: no second copy.** The filing step decides, per kind, and a re-run
  never writes "name (1).mp4": a **YouTube** video already filed under its id is left as it is;
  a **direct** file with the same name and size counts as already there (a different file under the
  same name makes the job fail with "already exist", it is never overwritten); a **podcast** episode
  with the same name *and the same size* is the same episode (an episode whose size changed since is
  filed as "(2)", the one place a second file can appear); a **torrent** is hardlinked file by file, a
  file that is the same inode is "already there", other content under the same name is a conflict and is
  never overwritten. If the file was deleted, it is filed again. Detecting a deleted file to hide the
  question is not done (#138 is out of scope there).
- **Torrents.** The reconciler never removes a finished torrent, so after `done` it normally still
  sits in qBittorrent. Adding a magnet that qBittorrent still has is refused ("Fails."), so a re-queued
  torrent goes through one shared function, `apiutil.restart_torrent` (also used by Try again,
  `POST /api/magnet` and the search's magnet and `.torrent` routes for a re-queued job): the torrent is
  **still there** → it is revived (rechecked when it is in `error`/`missingFiles`, resumed when
  paused) and no second add happens; the reconciler then organizes it again, hardlinking only what is
  missing; it is **gone** → the magnet (or the `.torrent` from its stored address) is added again, a
  real new download through the VPN. Both branches are tested against the fake qBittorrent only:
  **the first real use should be a small torrent** that is deleted from the library first (and a second
  one that is still in qBittorrent), before anyone offers it for a large one.
- **Pages.** The question is the dialog's notice (`#dl-notice`), the primary button becomes "Download
  again" and Cancel becomes "No" (no new look, docs/design.md). In the search one hit asks in the
  same way; a selection runs as always and then asks **once** ("3 of them already downloaded: download
  again?"), Yes sends exactly those hits again, No leaves the rows saying "Already downloaded (job #N)".
  The job list's recent rows of a `done` job get a **Download again** button with the cancel
  question's row question.

### Cancelling a download (issue #128)

A job that is `queued` or `downloading` has a **Cancel** button on the dashboard (Jobs tab; after a
short question in the row). It ends the job as `cancelled`: a status of its own, not `failed`, so
there is no error and no alert, and the finished list shows it with **Try again** (it can be
started again, and submitting the same video or magnet again does the same). The pollers never
start a cancelled video or episode again by themselves.

- `POST /api/jobs/{id}/cancel`: 200 with the job row; 404 for an unknown job or one the account
  does not own (an admin may cancel any job); 409 for a job that is `organizing` (it is being filed
  into the library and is let finish), `done` or `failed`. **Cancelling twice is fine** (the second
  answer is 200 again). A job with several owners (two followers of one channel) is cancelled for
  all of them; the row says `shared` and the question mentions it.
- **The order is the safety.** First the database: `jobs.cancel` is a compare-and-set from
  queued/downloading to cancelled, so a double click, or a download that ends at the same moment,
  has exactly one winner, and the worker's own moves (to organizing, done, failed) can no longer
  succeed on a cancelled job. Only the winner stops the work.
- **Own downloads (YouTube, podcast, direct).** The worker that runs the job gets a `CancelToken`
  (`ytp/cancel.py`). Its progress hook calls `token.check()` on every chunk, which raises
  `JobCancelled` and ends yt-dlp or the fetch; the ffmpeg process that yt-dlp has running (the
  merge, the audio extraction) is killed at once instead of being waited for. The work folder
  (`downloads/incomplete/<kind>/<key>/`, with the `.part` files and the ffmpeg intermediates) is
  removed in the worker's `finally`, as after any other end, so nothing reaches the library or
  Jellyfin. The worker then goes on with the next job. A cancel that arrives between the claim and
  the start is not lost (the worker reads the stored status after registering the token). At
  start every worker sweeps the work folders an earlier run left (which also covers a crash
  during a cancel). `downloads/incomplete/` is qBittorrent's temp path too, so only a folder that
  holds the marker file `.ytp-workdir`, written when the worker made it (`ytp/workdir.py`), is
  removed; a torrent's files in a folder called `youtube`, a loose file or a link are left alone
  (folders from before this version have no marker and stay until someone removes them).
- **Torrents.** The torrent is removed from qBittorrent with its files, but the files only when
  they are inside `downloads/` (the rule of the "no sources" give-up, #40); a torrent saved
  elsewhere is removed from the client and its files are left. If qBittorrent cannot be reached,
  the job is cancelled all the same and the reconciler removes the torrent at its next run that
  can reach qBittorrent (it looks for 24 hours after the cancel).
- Nothing in a request names a path: what is deleted is the job's own work folder, found from the
  job, and what qBittorrent deletes is what it lists for that torrent.
- Migration `0022_cancelled_jobs.sql` widens the `status` CHECK by `cancelled` (a table rebuild
  like 0018 and 0021: rows, ids, indexes, triggers and the id counter are kept). Migration
  `0023_job_types_in_code.sql` (#123) rebuilds `jobs` once more to drop the `type` CHECK and the
  redundant `jobs_status_priority` index; it carries 0022's status CHECK (`cancelled` included),
  every row and id, and the id counter over unchanged.

**The magnet link is kept for retries.** A retry needs the trackers, which the infohash alone does
not have, so migration `0003_job_source` adds `jobs.source` and the magnet endpoint stores the
original link there. It can contain a tracker passkey, so it is read only by the retry, never
returned by the API, never logged. Jobs made before the migration have no stored link; their retry
falls back to a bare `magnet:?xt=urn:btih:<hash>` (DHT and peer exchange find peers, but a private
tracker would need the link sent again). The database is `config/app.db`; it is covered by the
backups (#30) like the other secrets in `config/`.

## Job metadata (issue #14)

`ytp.metadata` defines what the user must say about a download, per type. `type` picks the
schema and uses the qBittorrent category names (`movies`, `series`, `audiobooks`, `music`):

| `type` | required | optional |
|---|---|---|
| `movies` | `title`, `year` (1870 to next year) | `paket` (true = the torrent holds several films, #84) |
| `series` | `title`, `season` (1 to 9999) | `episode` (1 to 9999); none = a season pack |
| `audiobooks` | `author`, `title` | |
| `music` | `artist`, `album` | |

`parse_metadata(dict)` returns the model or raises pydantic's `ValidationError` with one
error per field (`loc`, a machine-readable `type` such as `missing`, `name_empty`,
`year_out_of_range`, `extra_forbidden`, and a readable `msg`); used as a FastAPI body
(`body: Metadata`) it becomes the usual 422 response. Unknown extra fields are refused.
`metadata_to_json` gives the JSON object stored in `jobs.metadata` (no nulls, so a season pack
has no `episode` key); reading it back is `parse_metadata(json.loads(...))`.

All text values go through `safe_path_component` because they become folder names (#16): it
strips, normalises to NFC (one "ö", not "o" + diaeresis), and refuses empty or longer than
200 characters, `/` and `\`, control/invisible characters (newline, tab, NUL, bidi overrides),
and names of only dots. A colon, quotes, a leading dot and umlauts are fine; making a name safe
for a particular file system is #16's job. #16 reuses this function for anything else it
builds a path from.

## Versioned scripts, navigation and the form (issue #43)

* **Versioned static URLs.** The page (`GET /`, `/dashboard`) is served with `no-cache` and names
  every `/static/` file with `?v=<12 hex>`, a hash of all static files computed at start. A file
  asked for with `?v=` is cached for a year (`immutable`), one without it is revalidated every
  time. After an update the browser therefore fetches new scripts and can no longer combine a new
  page with old ones: that mix once made the form submit natively (the link went into the address
  and no job was created). The hash is also in `<meta name="ytp-static-version">` and at
  `GET /api/version`; an open page checks it every minute (and when the tab comes back) and shows
  a banner "The app was updated, please reload".
* **The form never submits natively.** `app.js` stops every `submit` event in the capture phase
  before anything else runs, and the form itself is `method="post" action="/reload-needed"`: if
  the scripts did not load at all, the browser posts to a page that says (in German and English)
  to reload with Ctrl+F5, instead of a GET with the pasted link in the address. A red notice on the
  page (`#js-warning`) stays visible until the scripts have run to the end; they hide it.
  `dashboard.js` is optional for the form: an old cached copy does not take the form down.
* **Layout (#56, #57, #107):** the logo and the navigation are a fixed sidebar glued to the
  screen's top-left corner, with a small icon per item and the language switch at its bottom; the
  status bars and the content sit to its right. The signed-in account is a circle with the first
  letter of the name at the top right. Each page has a large headline with its name (#58); there
  is no page description above the content. On a phone the sidebar is a menu button at the top left (☰) and the logo
  next to it, and the language switch and VPN dot are the last row at the bottom left; the button opens the same navigation tree as a panel, and the panel closes after a choice.
* **Navigation:** *Suche | Eingabe | Dashboard | Abonnements | Einstellungen | Anleitung* (Search |
  Input | Dashboard | Subscriptions | Settings | How to), 44 px high. *Dashboard* and *Settings*
  are expandable groups: the chevron toggles the indented sub-entries, the label opens the group's
  first page and expands it, and the group of the current page is expanded automatically. The
  current sub-entry is marked with `aria-current`; admin-only sub-entries are hidden for other
  accounts. *Subscriptions* is `/#subscriptions`.
  **Routes (#160):** `/` is the search (the start page, also after the sign-in); the input page (paste a
  link) is `/input`; `/#subscriptions` is the list; the old input deep links on `/` (`#download`,
  `#input`) still open the input page; `/search` still works. All of them serve the same page, the
  script picks the view (`Logic.pageView`).
* **The VPN indicator is a link** (the dot, and the problem banner) to `/dashboard#vpn`: the VPN
  sub-page with the state and the history of changes, scrolled into view.
* **"The watchdog does not answer" in the first minute** after the app started is reported as
  `starting` by `GET /api/vpn` (during an install or update the containers restart one after the
  other); later it is `unknown` as before.
