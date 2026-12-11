# YouTube (issues #17, #18, #19, #20)

The app reads a YouTube video's metadata (and, with #18, downloads it) with **yt-dlp used as a
library**: pinned in `app/requirements.txt`, never started through a shell.

## Channel avatar and banner for Jellyfin (#148)

The channel folder `<MEDIA_DIR_YOUTUBE>/<channel>/` gets two pictures that Jellyfin reads as local
images on its next scan, no Jellyfin API write and no new right:

| file | what | Jellyfin uses it as |
|---|---|---|
| `folder.jpg` (or `.png`/`.webp`, as delivered) | the channel avatar | the cover of the channel |
| `backdrop.jpg` (or `.png`/`.webp`) | the channel banner (`banner_uncropped`, else the widest banner thumbnail) | the background |

Only for the YouTube target `video`; podcasts and music keep their own covers (see "As a podcast
episode" for why there is no `folder.jpg` from a thumbnail there).

- **When.** After a video is filed into its channel folder, for a subscription's video and for a
  single video alike, the folder is noted in the table `channel_images` (migration 0027): one
  insert, the download queue never waits for it. Once after the update every existing channel
  folder is noted too; its channel id is read from the `<title> [<id>].info.json` next to the videos
  (a folder without a readable one is skipped and logged once, never guessed from the folder name).
- **Throttle.** The work runs in the scheduler job `channel-images`, which looks at **one channel per
  minute** (`channel_images.LOOKUP_INTERVAL_SECONDS`), so the first pass over many folders takes
  its time and never blocks a download.
- **Refresh rhythm.** After a success the images are looked at again after **30 days**
  (`REFRESH_DAYS`); after a failed lookup or fetch (a bot check, the network) after **3 days**
  (`RETRY_DAYS`); never earlier, never in a loop. A channel without a banner (or avatar) counts as a
  success for that picture. The state is in the database, so it survives a restart.
- **Fetching** is the path of the logo (#133): the channel info yt-dlp returns (one lookup gives
  avatar and banner), `SafeFetcher` over `YTDLP_PROXY` (with a socks5 proxy nothing is fetched),
  PNG/JPEG/WebP by their magic bytes only, at most 2 MiB (avatar) / 4 MiB (banner). The avatar is
  taken from the stored #133 logo when a subscription of the channel has one instead of being fetched
  twice. The browser fetches nothing.
- **Overwrite.** An existing image in the channel folder, also a hand-placed one, is overwritten
  (the owner's decision); one with another extension is removed so `folder.jpg` and `folder.png`
  never both exist. A file is only replaced when its bytes differ.
- **Safe writing.** A temporary file in the same folder is renamed over the target; the file names
  are fixed, nothing from the channel is used; the folder must resolve inside the library; the mode is
  the one of the videos beside it (Jellyfin reads through the "other" bits).
- **After a change** the debounced library refresh (`request_refresh`) runs, so Jellyfin picks the
  image up without a manual scan; without a change there is none.
- **Failure is harmless.** A failed lookup or fetch, a missing banner or a full disk is logged once
  (without the address's query string) and never fails the download, the filing, the subscription
  or a poll. No YouTube cookies, no workaround for the bot check ("YouTube wants proof...").

## The channel popup (#150)

`ChannelLister.list_tiles(channel_id, tab, limit)` lists one tab of a channel for the popup: the flat
listing of #137 (same yt-dlp restrictions, proxy and slots, no request per video) with yt-dlp's
`extractor_args` `youtubetab:approximate_date`, which turns YouTube's own "3 weeks ago" into a coarse
`timestamp` (days to weeks; several videos can share one). The popup shows it the way YouTube does,
relative ("vor 3 Wochen"), and the data says `approx: true`.

* **Tabs:** `videos` (no Shorts, no streams) and `streams` (live streams; a channel without live streams
  has no Streams tab: `available: false`, no error). The Shorts tab is never asked for.
* **Rules** (`video_filter.tile_skip_reason`): Shorts never; **finished live streams** (`was_live`) are
  shown; running (`is_live`, `post_live`), upcoming streams and premieres are not. The poller's own rules
  (`skip_reason`) are unchanged and still skip every stream.
* **Where it opens (MR B):** the channel name of a search hit; a **channel link** on the input page (the
  popup opens directly, "Subscribe" at the top); the **video link's dialog** has "All videos of the
  channel", which closes the dialog and opens the popup; every **subscription row** has "All videos". From
  the input page the page sends the pasted address (`channel`), which the server resolves with the
  subscription's own lookup and limits (kept ten minutes); a browser-sent `channel_id` is refused.
* **Paged and cached** (`channel_tiles.py`): 24 tiles a page, at most 1000 per channel; a listing is kept
  ten minutes and grown on demand (it asks yt-dlp for more entries than the last time), so scrolling does
  not list the channel again; one listing at a time per channel and tab. A bot check is not worked around:
  the popup says it clearly.

## Playlists (#156)

A playlist can be listed, downloaded and (in a later part) subscribed. This is the **server core**; the
popup and the dialogs on the input page are the next part, the Jellyfin collection and playlist and the
subscription come after that.

* **Only public and unlisted playlists.** `ytp/playlists.py` takes the playlist id out of the pasted text
  (`youtube.com/playlist?list=`, a video link with `&list=`, `youtu.be/<id>?list=`) and rebuilds the one
  address yt-dlp is given from it (`https://www.youtube.com/playlist?list=<id>`); a start time, a tracking
  tail or the video of a `watch?v=` link are dropped. The id must be a `PL...` (made by a person), `UU...`
  (a channel's uploads) or `OLAK5uy_...` (a YouTube Music album) id. **Refused, each with its own message
  and `kind`:** the automatic mixes `RD...` (`mix`), Watch later `WL`, Liked videos `LL`, `LM` and
  favourites `FL...` (`personal`: they need a login); anything else is `invalid`. A **private** playlist
  cannot be told from its id: the listing says so (`private`; yt-dlp sometimes reports it as "does not
  exist", then the message says both).
* **Listing** (`ChannelLister.list_playlist`): the flat listing of #137 again: the same restricted yt-dlp
  (`allowed_extractors` is exactly `youtube` and `youtube:tab`, which is what yt-dlp calls a playlist page),
  proxy, cookie copy and slots, no request per video, throttled by the two slots. Entries come **in the
  playlist's order** (never sorted), each with **its own channel** (a playlist mixes channels), and the
  placeholders of deleted and private videos (`[Deleted video]`, `[Private video]`) are left out. **Shorts
  are always left out** (and running streams and premieres), the popup's rules (`tile_skip_reason`: a
  `/shorts/` address or `media_type short`, or at most three minutes long **and** known to be vertical;
  the flat list rarely says the size, so a vertical clip that carries neither marker passes). Finished
  live streams stay. **A bot check is reported, never worked around** (no cookies, no login, no other
  address).
* **Routes** (every one needs a signed-in account, the right of downloading a video): `POST
  /api/playlists/probe {link}` answers `{playlist_id, title, owner, paced_from}` (and warms the first
  page); `GET /api/playlists/{id}/videos?offset=&limit=` answers 24 tiles a page in the playlist's order
  (`PlaylistTileLister` on the same `ChannelTiles` cache as a channel: kept ten minutes, grown on demand,
  one listing at a time per playlist, at most 1000 tiles). The id is **checked against the pattern on
  every route** (the page never names anything else), and a tile is the same search hit the channel popup
  has (the download dialog takes it as it is), with `suggested_metadata.channel` the video's own channel
  and `.artist` the same without " - Topic". Already downloaded and queued videos are marked (#138).
* **A big download is paced.** Below `PACED_FROM` = **50** videos the page sends one ordinary
  `POST /api/youtube/download` per video, as for any selection (no second submit path). From 50 videos
  on, hundreds of jobs at once would swamp the queue and the home connection, so the page asks for a
  **run**: `POST /api/playlists/{id}/run/preview` (what it would take: count, size estimate, free space;
  nothing is queued) and `POST /api/playlists/{id}/run` (start). It is the back catalogue's machinery
  ([below](#loading-a-channels-whole-back-catalogue-137), `backcatalog.py`): a few videos at a time, after
  every other job, with `BACKCATALOG_RATE_LIMIT`, paused (never worked around) by a bot check, repeated
  network failures or a full disk, continued after a restart. `GET .../run`, `POST .../run/pause`,
  `/continue` and `/cancel` control it (the person who started it, or an admin; others get 404). One run per
  playlist at a time.
  * The body is the download dialog's confirmed options for the whole run: `videos` (`"all"`, which also
    takes what the popup has not loaded yet, or a list of video ids), `target` (`video` or `music`),
    `audio_only`, `max_height`, `sponsorblock`, and the one override of the dialog, `channel` (the folder,
    or the artist of music) and `album`. **The names of the videos are the server's own**, from its
    listing (`sanitize_name`), never the page's. Resolution and SponsorBlock go through the same
    `apiutil.job_options` as a single download, so the same rights apply (403 without the right), and
    every job is built with `YoutubeJobMetadata`, the one model of a YouTube job.
  * **Music without an album** is filed as `Singles` under the artist (the artist is the video's channel
    without " - Topic"); the playlist's name is never an album. A single music video downloaded by hand
    keeps its old rule (the album is named like the track).
  * Videos the queue already knows (a job in ANY state), Shorts, running streams and premieres are left
    out and counted in the preview.
* **Subscribing (part 4, the server).** A playlist can be subscribed to like a channel
  (`/api/playlist-subscriptions`, `ytp/playlist_subs.py`, `ytp/playlist_poller.py`): a subscription is the playlist's
  row with `subscribed = 1`, shared by everybody who follows it (the settings are the first subscriber's; it ends,
  with its memory, with the last follower; the row, the files, the runs and the Jellyfin ids stay). The subscriber
  chooses the target (Video, or Music = audio only), the resolution and SponsorBlock where the account may (the rules of
  a single download), and optionally **"Load whole playlist"**, which is the paced run of part 1 with the
  subscription's options, owned by every follower (`/backcatalog/preview|""|pause|continue|cancel`, the answers of a
  channel's back catalogue).
  * **Only new videos are loaded.** What is in the playlist when it is subscribed to is the **baseline**
    (`playlist_videos`, state `baseline`) and never loaded by a poll. The poller (the channel poller's machinery:
    the server's channel interval, always fixed; a longer wait after an error; "check now") asks for the whole playlist
    with the flat listing (the restricted yt-dlp, the proxy and the slots of every lookup; **a bot check is
    reported and recorded, never worked around**), because a playlist's RSS feed lists only its latest entries, and
    compares it with what it has seen: a video it does not know is new. A new video is queued like any subscribed
    video: Shorts, live streams and premieres are left out (`skip_reason`), the names come from the listing (a
    music track: the artist without " - Topic", album `Singles`), the job belongs to every follower, and a video the
    queue already knows (a job in ANY state) is never queued again by a poll. At most 50 per look; the rest at the next.
  * **A video that left the playlist is only noted.** After **two complete listings in a row** without it
    (`playlist_subs.ABSENT_AFTER`) it is `absent` (an incomplete or empty listing, a hiccup or a toggled privacy
    never counts); the Jellyfin step then takes it out of the collection / playlist **once** (`playlists.jellyfin_dirty`).
    The file stays on disk, the item stays in Jellyfin, a job is neither made nor removed; when the video is back in the
    playlist it goes back into the collection.
  * **The page** (look: [design.md](design.md#subscribing-to-a-playlist-156)): "Subscribe" in the playlist's
    popup opens the dialog's playlist variant (Videos or Music, resolution, "Load whole playlist"); the subscriptions
    page has a "Playlists" group whose row has Check now, All videos, Load whole playlist and Remove.
  * Migration `0032` (additive: columns on `playlists`, the tables `playlist_followers` and `playlist_videos`).
    No Settings window for a playlist subscription: target and resolution are chosen when subscribing; to change them,
    remove it and subscribe again.
* **Jellyfin (part 3).** What came from a playlist also becomes a **collection** (videos, named after the
  playlist) and a **shared playlist** in the playlist's order (music) in Jellyfin; how, and what is proven
  where, is in [jellyfin.md](jellyfin.md#collections-and-playlists-of-youtube-playlists-156). The job carries the
  playlist id (`YoutubeJobMetadata.playlist`; `/api/search/download` takes an optional `playlist`, checked against the
  playlist pattern, and the server names the row from its own listing, never from the page), and a finished file is
  noted in `playlist_files` (migration `0031`, additive: two nullable columns and a table).
* **The page** (the look is in [design.md](design.md#the-playlist-popup-156)): a **playlist link** on the input page
  opens the playlist popup directly (the address is sent to `POST /api/playlists/probe`, then the tiles are asked by
  the id the server answered); a **video link that carries `list=`** keeps the dialog and offers **"Whole playlist"**,
  which opens the same popup; a mix or a personal list is a message under the field. In the popup **"Select all"**
  loads every page (the server holds at most 1000 videos of a playlist) and ticks them, a selection goes to the one
  download dialog: below 50 videos one `/api/search/download` per video (music: the artist without " - Topic",
  album "Singles", audio only), from 50 a paced run after a question (`/run/preview`, then `/run` on Start). The
  tiles of a run say "Loading bit by bit"; the jobs show in the job list as "Back catalogue" like a channel's.
* **Data (migration `0030_playlists.sql`, additive except one table rebuild).** A table `playlists` (one
  row per playlist id; the subscription settings and the Jellyfin ids of the next parts hang on it) and
  `backcatalog_runs.playlist_ref`: a run belongs to a channel, a Mediathek programme **or** a playlist.
  SQLite cannot relax a CHECK in place, so `backcatalog_runs` is rebuilt, the way 0028 did it (same rows
  and ids, the AUTOINCREMENT counter carried over). **Take a backup before the update** (`make backup`):
  this is a migration that rewrites a table in use. The previous release still runs on the new schema (it
  reads rows by name and writes channel runs as before; a playlist run it meets has no channel and is
  skipped by its manager).

## Probe: `POST /api/youtube/probe`

```bash
curl -u admin http://<vm>/api/youtube/probe -H 'Content-Type: application/json' \
     -d '{"url": "https://youtu.be/dQw4w9WgXcQ"}'
```

Returns `video_id`, `url`, `title`, `channel`, `channel_id`, `duration` (seconds), `duration_text`
and `thumbnail`. Nothing is downloaded or stored.

| Answer | Meaning |
|---|---|
| `200` | the metadata |
| `422` | the text is not a single-video YouTube address (field-level error on `["body","url"]`) |
| `404` `{"kind": "private"\|"unavailable"}` | private, or deleted/removed |
| `403` `{"kind": "region"\|"age"\|"members"}` | blocked in this country, age-restricted, members-only |
| `409` `{"kind": "live"}` | a live stream or premiere that has not ended |
| `502` `{"kind": "bot_check"\|"network"\|"unknown"}` | YouTube asked for proof of being human, could not be reached, or something unexpected |
| `504` `{"kind": "timeout"}` | no answer within `YOUTUBE_PROBE_TIMEOUT` seconds (default 25) |
| `429` `{"kind": "busy"}` | more than two probes at the same time |

Every failure has a stable `kind` (for the UI to translate) and a readable English `detail`.

## What is accepted, and why it is safe

- Only **one video** on `youtube.com` (also `www.`, `m.`, `music.`) or `youtu.be`: `watch?v=`,
  `/shorts/`, `/embed/`, `/live/`, `youtu.be/ID`. Any other site, a login in the address, a port,
  a playlist, a channel or a `@handle` is refused with a 422 before yt-dlp sees anything.
- yt-dlp is not given the pasted text. It gets `https://www.youtube.com/watch?v=<id>` rebuilt
  from the extracted 11-character id, so a `list=` parameter, a start time or any tail is gone.
  **No playlist expansion** (`noplaylist`).
- Options are fixed in code (`ydl_options`, pinned by tests): metadata only, YouTube extractors
  only, no cache, no config files, no retries, short socket timeouts, no `file://` URLs.
- A probe never hangs a request: it runs in a worker thread, the request waits at most
  `YOUTUBE_PROBE_TIMEOUT`, and at most two probes run at once.

## Download: `POST /api/youtube/download`

```bash
curl -u admin http://<vm>/api/youtube/download -H 'Content-Type: application/json' \
     -d '{"url": "https://youtu.be/dQw4w9WgXcQ", "channel": "Rick Astley", "title": "Never Gonna Give You Up"}'
```

`channel` and `title` are the names the user **confirmed** (the probe suggests them; they are
editable). They become folder and file names, so they pass the same rules as the torrent
metadata (`safe_path_component`: no `/`, `..`, control characters, at most 200 characters, NFC).

| Answer | Meaning |
|---|---|
| `201 {"id", "video_id", "type": "youtube", "status": "queued", "duplicate": false}` | queued; the download runs in the background |
| `200 {... "duplicate": true}` | this video is already queued, downloading or done: the existing job is returned |
| `422` | bad address or names (field-level errors on `["body","url"]`, `["body","channel"]`, `["body","title"]`) |
| `503` | the database is not available |

Sending a **failed** video again retries it (same job, status `queued` again, new names).

**Progress** is the job's status, as for torrents: `queued`, `downloading`, `organizing` (being
filed), `done`, or `failed` with a readable reason (private/deleted/region/age, YouTube not
reachable, not enough free space, ...). One download runs at a time. The queue is the database
and is ordered by high priority, then the manual queue position (drag or ↑/↓ on the dashboard,
#85), then age; after a restart the interrupted jobs start again from the beginning, nothing is
lost.

**Where it ends up:** `<MEDIA_DIR_YOUTUBE>/<channel>/<title> [<video id>].mp4`, plus
`<title> [<id>].jpg` (the thumbnail, which Jellyfin uses as the poster) and
`<title> [<id>].info.json`, and Jellyfin is asked to refresh that library (debounced, #11). The
issue text says `/data/media/youtube/...`; the stack's real library folder is `MEDIA_DIR_YOUTUBE`
(`Youtube`) directly under `/data`.
- **Not seen half-done:** the download works in `downloads/incomplete/youtube/<id>/`, which Jellyfin
  does not read, and the files are moved (a rename) into the library only when everything is
  complete, the video last. The work folder is deleted on success and on failure; a file that is
  already in the library is never overwritten.
- **Format:** H.264 video + AAC audio in an mp4 where YouTube has them (plays everywhere, Jellyfin
  direct-plays it), at most `YOUTUBE_MAX_HEIGHT` pixels high (default 1080, `0` = no limit; a
  10-minute video is around 100 to 300 MB at 1080). Merging YouTube's separate video and audio
  streams needs **ffmpeg**, which is installed in the image.
- **`.info.json` is a summary, not yt-dlp's file:** yt-dlp's own `.info.json` contains the signed
  stream addresses with the downloader's IP address in them, which must not sit in a library that
  Jellyfin (and anyone with the share) reads. We write the harmless fields: id, title, channel,
  duration, upload date, description, tags, size.
- The download goes out the same way as the probe (through the VPN by default, see below), with
  retries for flaky connections.
- **Known risk, not yet tried for real:** yt-dlp wants a JavaScript runtime (deno) for some YouTube
  formats ("some formats may be missing" is logged without one). Listing the formats of a video
  worked without one on the dev machine (53 formats, all the H.264 video and AAC audio ones among
  them), but a full download was only run through the fakes here (no ffmpeg on the dev machine);
  `tests/system/test_c18_youtube_download.py` does it for real in the built image. If downloads
  start failing with `n challenge` or "format not available" errors, a JS runtime in the image is
  the next step.

## Subscriptions: `/api/subscriptions` (issue #19)

A subscription is a channel the app watches for new videos (the polling itself is #20). The
channel's list of videos is keyed by the channel id (`UC...`, 24 characters), not by the `@handle`,
so the id is looked up **once**, when subscribing, and stored.

- `POST /api/subscriptions {"channel": ..., "name": ..., "backfill": 0}`. `channel` can be the
  channel id, an `@handle`, a `youtube.com/channel/UC...`, `youtube.com/@handle` or the old-style
  `youtube.com/c/name` / `youtube.com/user/name` address (optionally with a tab like `/videos`),
  or the address of **one video** (which is how a video's "Subscribe to the channel" tick works:
  the channel is read from the video). The input page also takes a channel address itself: it opens
  the channel's popup with all its videos (#150), whose "Subscribe" opens the subscribe options (the
  dialog of #140), which offer "Load whole channel". A single video's dialog offers it
  too, next to its subscription tick, and for a channel that is already followed instead of the tick
  (#144; the subscriptions page offers it as well). All of them end in the same stored `UC...` id (`tests/system/test_c20_channel_listing.py`
  checks `@mkbhd`, `/c/mkbhd`, `/user/marquesbrownlee`, `/channel/UC...` against real YouTube).
  Everything else is refused with a message, the same way as for videos (other sites, ports,
  logins, playlists), and what yt-dlp gets is rebuilt from the parsed value. The lookup uses the same proxy and
  restricted yt-dlp as the probe (YouTube extractors only, nothing downloaded, nothing cached).
  Answers: 201 with the subscription; 200 `duplicate: true` if the channel is already subscribed
  (nothing changes, whatever address was used); 422 per field; 409 above 200 subscriptions; a failed
  lookup keeps the probe's `kind` and status (`not_found` 404 for a channel that does not exist,
  `network` 502 for YouTube/VPN problems, ...).
- `name` is the **library folder** the channel's videos will go to (default: YouTube's channel
  name, with `/` and `\` replaced by `-` and control characters dropped; the channel id if
  nothing usable is left). An explicit name goes through the same check as everywhere else.
- `backfill` (0-15, default **0**) is how many of the channel's existing videos the first poll
  should also fetch. The default means: **only videos published after subscribing; the back
  catalogue is never downloaded.** 15 is the size of a channel's RSS feed (the list from yt-dlp
  is longer, but the limit stays). A person can load the whole back catalogue on purpose and
  slowly: see [Loading a channel's whole back catalogue](#loading-a-channels-whole-back-catalogue-137).
- `max_height` (#65) is the resolution cap for the channel's new videos: `0` (best) or one of
  2160, 1440, 1080, 720, 480, 360; missing/null = `YOUTUBE_MAX_HEIGHT`. It is set on `POST` and
  changed with `PATCH /api/subscriptions/{id} {"max_height": ...}`; both need the account's
  resolution right (an admin always has it, `docs/accounts.md`). A subscription is shared, so the
  value applies to everyone who follows the channel; `GET` shows it.
- `GET /api/subscriptions` lists them (by name) with `last_checked`, `last_error` (both empty
  until the poller of #20 has run; it records them with `subscriptions.record_poll`) and
  `max_height`.
- `DELETE /api/subscriptions/{id}` unsubscribes (204; 404 if unknown). Videos already downloaded
  stay where they are.
- **The logo** (#133): the channel avatar is read from the channel info yt-dlp already returns
  (`avatar_uncropped`, else the largest square thumbnail), fetched once through `SafeFetcher` over
  `YTDLP_PROXY`, and stored under `/config/logos/` as `channel-<id>.{png,jpg,webp}` (at most 2 MiB,
  magic bytes only). The poller fetches it for an existing subscription without one and refreshes
  it at most every 30 days. The browser loads `GET /api/subscriptions/{id}/logo`, never YouTube;
  `GET /api/subscriptions` has `logo: true/false` per row. A failed fetch never fails the
  subscription or the poll.
- `POST /api/subscriptions/{id}/poll` is the "check now" button of the page (#27): it polls that
  channel at once (see Channel polling below) and answers with the subscription and `queued`.

## Channel polling (issue #20)

A scheduler job (`subscription-poll`, every minute) looks at the subscribed channels that are due
and queues their new videos in the same queue as `POST /api/youtube/download` (#18). Everything
after that is the normal download path: job list, retry, filing, Jellyfin refresh.

- **Where the list of new videos comes from (changed 2026-11).** YouTube's RSS feed
  (`feeds/videos.xml?channel_id=UC...`) answered **404 for every channel** from 2026-11-04 on, from
  the VM host and from the container, also for the playlist variants; public reports say it does
  that for whole networks, on and off, since December 2025. The poller therefore asks **yt-dlp
  first** (`app/ytp/channel_videos.py`): the *flat* listing of
  `https://www.youtube.com/channel/<id>/videos`, the 30 newest entries (cut off after 30: yt-dlp
  would otherwise page through the whole channel), one request, no extraction of the single
  videos. That tab lists neither Shorts nor live streams. Same proxy (`YTDLP_PROXY`), same
  restricted yt-dlp as every other lookup. The RSS feed is the **fallback** if the listing fails
  (a bot check, a timeout, ...): it has dates and the Short signal for free, but it is the part
  that breaks. Why yt-dlp first and not the other way round: it works now, its path is exercised
  every hour instead of a fallback nobody notices, and a doomed 404 per channel per hour is
  avoided. The RSS feed is fetched through the same proxy, without following redirects, with a
  15-second timeout and a 1 MB limit.
- **The list has no dates.** A flat yt-dlp entry carries id, title and duration, but no upload
  time. So the poll walks the list from the newest video and stops at the first video that is
  **settled** (an earlier poll saw it through: `subscription_seen_videos`, migration 0012) or **older
  than the subscription**. A video it does not know is dated by one yt-dlp look at it, the same look
  that decides live / premiere / Short (#39), so the cost is no more than before: one look per new
  video. A video with a job, or one that was skipped on purpose, is known without a look. If a
  look fails for a passing reason (network, bot check, timeout) or the 8 looks of a poll are used,
  the poll stops there, nothing is marked settled and the next poll starts again at the newest
  video (jobs already made are not repeated). A video that can never be looked at (private, members
  only) counts as new, so its job shows the reason. Somebody newly following a channel clears the
  settled list, so the videos already queued become theirs too (#44). The first poll after this
  update costs one look per existing subscription (the first video without a job); nothing is
  downloaded that was not new. One gap: a video published in the minute between subscribing and
  the first poll can be taken for old if a newer old video is above it; the list is newest-first,
  so in practice only that minute is affected.
- **Errors say what happened.** The old text "YouTube has no feed for this channel (HTTP 404)" was
  wrong when YouTube as a whole is the problem. Now: the channel does not exist any more (yt-dlp
  says so: "YouTube says this channel does not exist any more"); or both the list and the feed
  failed, which is YouTube's side ("YouTube is not giving out video lists right now ...", a bot
  check has its own text with the `YTDLP_PROXY` hint); or nothing reaches YouTube at all (the VPN
  text, and the run stops after the first channel). Errors about YouTube as a whole share one
  text for every channel, which is how the alert monitor recognises them: **one** alert
  (`youtube_unavailable`) instead of one per channel; it comes again only if the problem went away
  and returned.
- **The XML is untrusted.** Any `<!DOCTYPE` or `<!ENTITY` makes the feed be refused before it is
  parsed (a real feed has neither; they are what entity-expansion attacks need), so the standard
  library parser is enough and no dependency was added. Only the video id (11 characters), the
  title and the publication time are taken; the feed must name the channel that was asked for.
  Titles are made safe as folder/file names (`/` and `\` become `-`, control characters go; the
  video id if nothing is left).
- **How often:** the channel's own interval, else the server default (`SUBSCRIPTION_POLL_MINUTES`
  is its initial value: default **60**, 15 to 1440, `0` = never poll; an admin can change it in the
  app, see [Check interval and check time](#check-interval-and-check-time-79)). Without a check
  time each channel gets its own interval between 0.8 and 1.2 times that (fixed per channel,
  derived from its id), so they drift apart, and the run pauses 3 to 8 seconds between two channels
  and takes at most 20 per minute. After an error a channel is tried again after 10 minutes
  instead.
- **First subscribe:** only videos published **after** subscribing are downloaded; the back
  catalogue never is. `backfill` (see Subscriptions above) is the exception, for the first poll
  only, and so is a back-catalogue run that a person starts (#137, below): the poller itself
  never takes an old video. A video published before the subscription never counts, however late it shows up.
- **Which videos are "seen":** the ones the queue already has a job for, in any state. The unique
  index of `jobs` decides, so a video you downloaded by hand, or that two channels both list, is
  fetched once; and a video that **failed is not queued again** by every poll: it sits in the job
  list with its reason and a **Try again** button. This replaces yt-dlp's `--download-archive`
  from the issue text: the queue already is the record, an archive file would be a second one that
  can disagree with it (a failed download is not in the archive, so it would be re-attempted each
  hour; a manual download is not in it either), and there is nothing extra to back up or clean up
  when a channel is removed.
- **One channel failing does not stop the others.** The reason goes to the subscription's
  `last_error` (the list shows it) and `last_checked` is set either way. If the feed cannot be
  reached at all (VPN down) the run stops after that first failure instead of trying every
  channel, and the others stay due.
- **One Jellyfin refresh per batch:** the poller wakes the download worker once at the end; the
  library refresh is debounced by `LibraryRefresher` (a batch of videos finishing together causes
  one refresh per library after things have been quiet for a while).

### Loading a channel's whole back catalogue (#137)

`backfill` stops at 15 because the poller works from the RSS feed. yt-dlp can list every video of
a channel, so a person can ask for all of them, **slowly**, with "Load whole channel" on the
subscription (YouTube channels only; the choice is in the subscribe dialogs, and in a video's dialog next to its subscription tick (#144),
but it never starts by itself: it needs the count and the confirmation first). It is never automatic, and nothing in it works around
YouTube's bot check: when YouTube asks for a check, the run **pauses**.

- **Start:** `POST /api/subscriptions/{id}/backcatalog/preview` lists the channel (the same flat
  yt-dlp listing of the `/videos` tab, same proxy and restricted yt-dlp as the poller, nothing is
  downloaded, no video is looked at one by one; at most 5000 videos) and answers what a run would
  take. The page shows it as a question: "840 videos are not downloaded yet, about 310 GB
  (estimate)", with Start and Not now. The count leaves out what the poller leaves out (live
  streams, premieres, Shorts: `video_filter.skip_reason`, judged from the listing's own fields)
  and every video the queue knows, **in any job state**. The estimate is the sum of the durations
  times a typical bit rate for the channel's resolution cap (audio only: 128 kbit/s); "at least"
  when some videos have no length. `POST /api/subscriptions/{id}/backcatalog` starts it with the
  list of the preview (a fresh listing if the preview is older than 10 minutes). The channel's
  target, audio-only setting and resolution cap apply, like for new videos.
- **Pacing:** the run does not queue everything. A scheduled job (every 30 s,
  `ytp.backcatalog.BackcatalogManager`) keeps at most **3** jobs of the run waiting and adds the
  next ones as they finish. One run per channel (a finished or cancelled one is replaced).
- **Lowest priority:** back-catalogue jobs sort **after every other job** (`jobs.QUEUE_ORDER`),
  also after videos queued earlier; a person can still make one high priority. **A running download
  is never interrupted** (one worker serves the YouTube queue): a new video or a link pasted by
  hand waits, at most, until the video that is downloading has finished. At 1 MB/s a 2 GB file
  takes about 35 minutes. The start question says so.
- **Bandwidth:** every back-catalogue download is limited with yt-dlp's `ratelimit`, default
  **1 MB/s**, setting `BACKCATALOG_RATE_LIMIT` (`1M`, `500K`, ...; [configuration.md](configuration.md)).
  The limit belongs to the job (`jobs.backcatalog_run_id` and `"backcatalog": true` in its data), so
  it also holds when a job is retried from the job list or the same video is sent again from the
  input page. Normal downloads are not limited. The job list shows "Backkatalog" in the meta line.
- **A bot check or YouTube trouble pauses the whole run:** a `bot_check` at once, `network`
  failures after two in a row, for **6 hours**; then it continues by itself. The video that hit
  the check is queued afresh (a video gives up after 3 such tries and shows as failed). Nothing
  retries in a loop and nothing changes the cookies or the address. The subscription shows the
  pause and its reason ("paused, YouTube asks for a check; continues 18:40"). Waiting jobs of a
  paused run are held back, they are not claimed.
- **Disk:** with less than 4 GiB free (twice the downloader's own 2 GiB guard) the run stops with
  the reason "disk" and stays stopped until a person presses Continue.
- **Visibility and control:** the subscription shows "Backkatalog: 120 / 840 · running" (and
  ", 3 failed"), with **Pause / Continue** and **Cancel back catalogue** (two clicks).
  `POST .../backcatalog/pause|continue|cancel`. Cancelling deletes the run's waiting jobs; the
  download that is running finishes and finished files stay. A run is shared like the
  subscription: everybody who follows the channel sees and controls it, and the jobs belong to
  all of them.
- **Restart-safe:** the run, its list and the end of a pause live in the database
  (`backcatalog_runs`, `backcatalog_videos`, migration 0026). After a restart or an update the
  manager just continues; a download that was running goes back to the queue as always.
- **Not covered:** playlists; rotating addresses or cookies; a limit for normal downloads; stopping
  a running download to let a new video go first (if the owner wants that, it is a follow-up).

### Lives, premieres and Shorts are skipped (issue #39)

The poller does not queue live streams (running, announced or ended), premieres or Shorts. A
download of those fails ("not ended yet") or gives a clip nobody wanted, and the job list filled
up with failures. The rules (`app/ytp/video_filter.py`):

1. **A video that already has a job is never looked at again** (done, running or failed): the
   unique index of `jobs` decides, as above.
2. **Free signal first:** the feed links a Short as `youtube.com/shorts/<id>`. Such an entry is a
   Short without any request.
3. **One yt-dlp metadata probe per NEW video** (nothing is downloaded), through the same proxy
   and with the same options as the form's probe. Probes are spread out (1 to 3 seconds apart),
   at most 8 per poll; further new videos wait for the next poll. It decides:
   - `live`: `live_status` is `is_live` or `was_live` (so a finished live stream also counts),
     `is_live` / `was_live` is true, or `media_type` is `livestream`;
   - `premiere`: `live_status` is `is_upcoming`, or yt-dlp refuses the video with "Premieres in
     ..." / "live event will begin". A premiere and a scheduled live stream look the same before
     they start, so both are called "premiere";
   - `short`: `media_type` is `short` or the page address is a `/shorts/` one, or the video is
     **at most 3 minutes long and its picture is taller than wide** (YouTube's own limit for a
     Short; the size is the top-level width/height or the tallest format). A vertical clip of
     under 3 minutes uploaded as an ordinary video is therefore skipped as well; a short
     landscape clip is not, and neither is a video of unknown size (an ordinary video is never
     dropped on a guess).
4. **The verdict is remembered** in `skipped_videos` (migration 0008, one row per subscription
   and video, removed with the subscription), so each video is judged once. The subscription
   list shows "skipped: 3" with the newest five (title and reason) in a folding detail. A
   skipped video is not a job and not a failure: `last_error` stays empty.
5. **A probe that cannot get an answer:** if YouTube cannot be reached (`network`, bot check)
   the rest of the poll's probes are not tried and the videos are judged at the next poll;
   a timeout postpones only that video. Nothing is remembered for them and nothing is queued.
   Any other failure (private, deleted, members-only, ...) queues the video as before, so the
   download names the real reason in the job list. A **members-only** failure is expected and
   creates no alert: a job that came from a subscription is dismissed for its followers right
   away (the failed row and its reason stay), while a video submitted by hand stays visible
   with the reason (#131).

Because the verdict is final, a **premiere is also skipped after it has aired** (it was judged
when it was announced), and so is a live stream after it has ended. Such a video can be fetched
by pasting its link in the form: **videos pasted by hand are never filtered.** Global or
per-subscription switches to allow one of the three kinds are a later step (the default is to
skip all three). The same rules apply to a channel followed as a podcast (#35) and to "Check now".

## As a podcast episode, optionally audio only (issue #35)

The download form has a **Target**: *Video* (as before, into `Youtube/<channel>/`) or *Podcast
episode*. For an episode the two name fields mean **podcast** (default: the channel) and
**episode** (default: the video's title), and the file goes where an RSS episode would
([podcasts.md](podcasts.md)): `Podcasts/<podcast>/<YYYY-MM-DD> - <episode>.<ext>`, dated with the
video's upload date. A podcast fed from YouTube and one fed from RSS therefore share one folder,
and nothing is overwritten (`(2)`).

**Audio only** (offered for episodes) keeps just the sound:

* yt-dlp is asked for the best AAC stream (`ba[ext=m4a]/ba[acodec^=mp4a]/ba`) and its
  `FFmpegExtractAudio` with `preferredcodec: best` **copies** it into `.m4a`; when YouTube has no
  AAC stream the Opus stream is copied into `.opus`. **Nothing is re-encoded** (no CPU, no quality
  loss) and nothing is ever converted to mp3 (a lossy copy of a lossy stream). m4a is preferred
  because every player, phone and Jellyfin client plays it and it can carry a cover; Opus is the
  fallback.
* The confirmed names are written into the file as tags with ffmpeg, again by copying the audio
  (`ytp/audiotags.py`): title = episode, artist = album = album artist = podcast, date = upload
  date, genre = Podcast, and the video's thumbnail as the **cover** (m4a and mp3; Ogg/Opus has no
  simple attached picture, so an `.opus` episode gets tags only). Tagging is best effort: if ffmpeg
  fails the untagged file is filed anyway and a warning is logged.
* Without *Audio only* the video itself goes into the podcast folder, with its thumbnail next to it
  (`<name>.jpg`), untagged.
* Why no `folder.jpg` from the thumbnail: the first video's picture would be the whole podcast's
  cover and would block the real cover of an RSS feed with the same name. The picture is embedded
  in each audio file instead.

The same video can be queued once as a video and once per target as an episode (the job key is
`<id>` for a video and `<id>@podcast` for an episode); asking twice for the same target is "already
in the system". `audio_only` is refused (422) together with the video target.

**Subscriptions**: a channel can be subscribed with the same target (`target: "podcast"`,
`audio_only`): its new videos are then queued as episodes of a podcast named after the channel (or
the name given), dated with the feed's publication date. Existing subscriptions stay on *video*.
Subscribing again to an already subscribed channel changes nothing, the target included: remove it
and subscribe again to change it.

Real test: `YTP_NETWORK_TESTS=1 make test-system` runs `tests/system/test_c35_audio_only.py` (needs
Docker): a real audio-only download, tags and cover read back with ffprobe, codec aac or opus.

## As music, optionally audio only (issue #36)

The same *Target* select has a third choice, **Music**. The two name fields become **artist**
(default: the channel) and **track title**, and an **album** field appears. The file goes where the
torrent organizer puts music albums, so tracks from YouTube and albums from torrents sit side by
side in Jellyfin's music library:

```
Musik/<artist>/<album>/<title>.<ext>
```

* **Album:** left empty it is a *single*: the album is named like the track (`Musik/Kraftwerk/Autobahn/Autobahn.m4a`).
  Typing a name such as `YouTube` collects tracks of one artist in one album folder. The server
  applies the default, so API users get the same.
* **Audio only** is offered like for podcasts and is switched on by the form when *Music* is chosen
  (a video file does not belong in a music library). It is the same helper as for episodes
  (docs above): AAC copied into `.m4a`, else Opus into `.opus`, never re-encoded. The tags written
  are title, artist, album, album artist, the upload date and the thumbnail as cover (m4a/mp3).
  Without audio only the video goes in with its picture beside it; Jellyfin's music library ignores
  it, which is the reason for the default.
* Names are the confirmed ones through the same name check as everywhere; the title is shortened to
  fit the file system; nothing is overwritten (`Autobahn (2).m4a`), and a symlink inside the library
  cannot lead the track outside it.
* The job key is `<id>@music`: one video can be a video, an episode and a track, once each. A
  subscription cannot target music (an artist/album per channel is not a sensible rule); a single
  track at a time.
* After the file is in, the app asks Jellyfin to refresh the music library (`MEDIA_DIR_MUSIC`).

Real test: `YTP_NETWORK_TESTS=1 make test-system` runs `tests/system/test_c36_music.py` (Docker).

## A Spotify playlist as music (issue #162)

Paste the link of a **public** Spotify playlist (`https://open.spotify.com/playlist/...`) into the
input field: a dialog reads the playlist, looks for the matching YouTube video of every track and,
after "Download the found tracks", queues one **audio-only music** job per track (the music target of
[above](#as-music-optionally-audio-only-issue-36), no video, no re-encode, tags and cover).

**This is unofficial and can break.** Spotify's Web API gives the tracks of other people's playlists
only to apps whose owner has Premium (February 2026), and there is no developer app here: no login,
no key, no `SPOTIFY_*` setting. The playlist is read from the page Spotify serves for its embedded
player (`/embed/playlist/<id>`, `ytp.spotify`). Spotify may change it at any time; then the dialog says
"Spotify changed its page, the playlist could not be read" and nothing else is affected. The nightly
network run (`tests/system/test_c162_live_spotify.py`) shows such a change in night-watch.

* **At most 100 tracks** are shown (measured 2026-12-11 on a 500-track playlist). The dialog says
  "Only the first 100 of 500 tracks could be read" (the real size comes from the playlist's own page)
  and imports those; the rest is not guessed.
* **Private, deleted and Spotify-made playlists** (Top Hits and the like) answer "not found": only a
  user's public playlist works.
* **The match** (`ytp.spotify_match`): a YouTube search of `Artist - Title` (flat, the same yt-dlp
  options as the search source), the video's length within 10 seconds of the track's, every word of
  the title in the video's title, the artist named by the channel or the title. Live, cover, karaoke,
  sped-up, slowed, reverb, nightcore, 8D, instrumental and remix versions are out unless Spotify's
  title says so. The artist's "- Topic" channel is preferred, then the artist's own channel, then an
  "official" title. **No confident match is "not found"; nothing is guessed.** Not spotDL's matcher:
  it works on YouTube Music, which this app does not use.
* **The names are Spotify's:** `<Music>/<artist>/<album>/<title>.<ext>` with the track's Spotify
  album (read from the track's page; `Singles`, or YouTube's own album, when Spotify gives none). The
  artist is the Topic channel's artist where the match is one, else the first Spotify artist.
* **Big imports are paced (the #156 rule):** fewer than 50 videos that the queue does not know yet
  are queued at once; from 50 on the dialog first asks (how many, how big, how slowly: the same
  question as a big YouTube playlist) and "Start" makes a paced run of the playlist machinery, key
  `spotify:<id>`: a few at a time with `BACKCATALOG_RATE_LIMIT`, paused by a bot check or a full
  disk, continued after a restart. Its controls are the playlist run routes with that key
  (`/api/playlists/spotify:<id>/run`, `/pause`, `/continue`, `/cancel`), for the account that
  started it (an admin: any).
* **Jellyfin:** the playlist becomes a shared Jellyfin playlist in Spotify's order, exactly like a
  YouTube playlist ([jellyfin.md](jellyfin.md#collections-and-playlists-of-youtube-playlists-156)):
  its row in `playlists` has the key `spotify:<id>`.
* **Following (part 2):** tick "Follow the playlist" in the dialog. Every day (`ytp.spotify_poller`,
  also "check now" on the subscriptions page, where it shows as a playlist marked "Spotify") the
  playlist is read again and every track that is new since subscribing is matched like in the import.
  What the playlist held when it was followed is never loaded. New tracks follow the same rule as the
  import: fewer than 50 are jobs, from 50 on a paced run. A track with no match is noted as "not
  found" and not searched for again (nothing is guessed); a failed YouTube search is tried again
  at the next look. Only the first 100 tracks can be seen, so a playlist of that size **cannot be
  followed** (new tracks at the end would stay invisible); one that grows past 100 says so in the
  subscription's error line. A track that leaves the Spotify playlist stays in the Jellyfin one.
* **A known video still joins the playlist:** a track whose video is in the queue or the library
  already (an earlier import, another playlist, a download by hand) makes no new job but is added
  to this playlist's Jellyfin playlist: its file is known from `filed_files` (every download notes
  where it was filed; an older one is found by its names), or, while its job is still going, the
  playlist `want`s the video and the finished job adds it. One video can belong to any number of
  playlists since migration 0034 (`playlist_files` is keyed by playlist, video and target). The
  Jellyfin playlist follows the tracks' places in the Spotify playlist.

API (any logged-in account): `POST /api/spotify/playlist {"link"}`, `POST /api/spotify/match
{"playlist", "tracks"}` (at most 10 tracks per call, so the page can show progress),
`POST /api/spotify/import/preview` and `POST /api/spotify/import {"playlist", "tracks"?}`. The server keeps the playlist it read for 15
minutes and queues only what it matched itself; the page never supplies a name.

## SponsorBlock: sponsor segments as chapters, or cut out (#152)

[SponsorBlock](https://sponsor.ajay.app) is a community database of the segments of a YouTube video that
are sponsor talk, self-promotion, "subscribe!" reminders, intros, outros and so on. yt-dlp can look
them up; this app lets an admin choose what happens to them.

**The setting** (the same pattern as the resolution: a server default, a choice of the subscription, a
choice of one download):

* **Off:** nothing is looked up, the download is exactly what it was before.
* **Mark** (the factory default): the segments become **chapters** in the file (title "[SponsorBlock]:
  Sponsor"), so Jellyfin shows them and you can skip them. Nothing is cut. For a video that has no
  segments and no chapters of its own nothing is written at all.
* **Remove:** the segments are cut out of the file. The cut is a **stream copy** (`ffmpeg -c copy`): no
  re-encoding, so it costs little CPU, about the time of copying the file. The price: the cuts land on
  **keyframes**, so a cut can sit a few seconds off. (yt-dlp can re-encode the whole video to cut exactly;
  that would take hours for a long 4K video on a small server, so it is never used.)
* **Categories** (server-wide, Settings, "Subscriptions & check times"): `sponsor`, `selfpromo` and
  `interaction` by default; `intro`, `outro`, `preview` and `filler` are optional boxes. Without any
  category nothing is looked up.
* **Where:** the server default is on the Settings page (admins); a subscription's own choice is in its
  Settings window ("Server default" follows the server); a single download chooses in the download dialog.
  The last two need the same right as the resolution (`can_set_resolution`; an admin always has it).
  A queued job or a back-catalogue run without its own choice follows the server default at the moment it
  runs. Applies to videos, podcast episodes and music (audio only too).

**Privacy and the VPN.** The lookup is made by the same yt-dlp object that downloads the video, so it goes
through the same proxy (`YTDLP_PROXY`, gluetun by default): there is no other HTTP client in the app for it
and no fallback to a direct request; if the proxy is down the lookup simply fails (see below). With
`YTDLP_PROXY` empty (the owner's explicit choice, see below) SponsorBlock goes out the same way as the
video. yt-dlp asks by a **hash prefix**: the request is `GET https://sponsor.ajay.app/api/skipSegments/<the
first 4 hex characters of sha256(video id)>?service=YouTube&categories=...`, and yt-dlp picks the right
video out of the answer itself, so the service never learns which video it was. The address is yt-dlp's
default and a constant in the code (`app/ytp/sponsorblock.py`), not a setting. `tests/unit/test_sponsorblock.py`
proves it with real sockets: the request reaches a fake proxy (also as a `CONNECT` for the https address),
carries the 4 characters and not the id, and with a refusing proxy nothing reaches the service directly.

**Failure is harmless.** yt-dlp itself raises when the service cannot be reached, which would fail the whole
download. The app wraps the three yt-dlp postprocessors involved (`SponsorBlock`, `ModifyChapters`,
`FFmpegMetadata`): an unreachable service, a 5xx answer or a broken one means one INFO line ("SponsorBlock is
not available (...), the download goes on without it") and the download continues; "no data for this video" is
not even a line. A cut or an embedding of chapters that fails keeps the downloaded file as it is (yt-dlp writes
the cut to a new file and renames only when it worked; if the renaming itself stops half-way the original is
put back) and logs a warning. The job never fails because of SponsorBlock. The names and signatures of yt-dlp's
classes that this relies on are pinned in `tests/unit/test_sponsorblock_ytdlp_pins.py`: an update of yt-dlp
that changes them fails the build instead of silently dropping a guard.

The library's `.info.json` of the video says what happened (`"sponsorblock": {"mode", "segments", "cut",
"unavailable"}`) and shows the real duration after a cut. `tests/system/test_c152_sponsorblock.py` (opt-in,
needs the VPN proxy) checks against a real video that Mark gives chapters and Remove a shorter file.

## Through the VPN or not (recommendation; the owner decides)

By default yt-dlp asks YouTube **through the VPN**: `YTDLP_PROXY=http://gluetun:8888` is gluetun's
own HTTP proxy, switched on with `HTTPPROXY=on` (URL logging off). It listens inside the stack's
bridge network only and is not published. If the VPN is down, the proxy fails and the probe says
"YouTube could not be reached"; nothing goes out on the home line.

Recommendation: keep the VPN route, because it costs one setting and keeps the home address out
of YouTube's logs. The price: YouTube sometimes distrusts VPN addresses and answers "confirm you're
not a bot" (kind `bot_check`). If that happens too often, put **`YTDLP_PROXY=`** (empty) in `.env`
and `docker compose up -d`: yt-dlp then asks directly from the home line.

## "YouTube wants proof that you are not a bot" over the VPN

YouTube often refuses requests from VPN exit addresses (a data-centre address, shared by many) with
"Sign in to confirm you're not a bot". The app reports that as `bot_check` (HTTP 502). The form
shows the reason next to the address field and leaves channel and title open for typing, so a
download can still be started by hand; the download itself will meet the same wall and fail with
the same reason in the job list ("Try again" later or from another route, see below).

**What was checked (yt-dlp 2026.10.26, the version pinned, which is also the newest on PyPI):**

* The app image has **no JavaScript runtime** and no `yt-dlp-ejs`. yt-dlp warns "No supported
  JavaScript runtime could be found" (reproduced with the pinned version) and then asks YouTube
  with **one** client only, `visionos` (its `_DEFAULT_JSLESS_CLIENTS`). With a runtime it uses
  `tv_samsung`, `visionos` and `web`, so a block of one client no longer ends the lookup.
* Runtimes yt-dlp can use: **Deno >= 2.3** (the only one enabled by default), Bun >= 1.2.11,
  Node >= **22** (must be enabled with `js_runtimes`) and QuickJS. Debian 12's `nodejs` is 18:
  not usable. Deno is one static binary (`COPY --from=denoland/deno:bin-<version> /deno
  /usr/local/bin/deno`, pinned by digest).
* The solver script for the signature and "n" challenges comes from the package `yt-dlp-ejs`
  (PyPI, 0.8.0), which `pip install "yt-dlp[default]"` brings; without it yt-dlp would have to
  download it from GitHub (`remote_components`, off by default). The requirements pin only
  `yt-dlp` today.
* Not measured: the development machine reaches YouTube over the home line, not the VPN, so the
  block cannot be reproduced here and **nothing below is a claim that it fixes the block**.

**Recommendation, cheapest first** (the owner decides; none of it is done yet):

1. **A different VPN server or country** (`VPN_SERVER_COUNTRIES` / the `.ovpn` file): exit
   addresses differ a lot in how YouTube treats them. Costs nothing, try it first.
2. **Give yt-dlp its JavaScript runtime**: Deno from the official image plus `yt-dlp-ejs==0.8.0`
   in `app/requirements.txt`, so the default clients (three instead of one) are used. About 100 MB
   more in the image and two more pinned things to keep current, but no secret and no change of
   route. It is the most likely improvement that stays inside the VPN; to be tried on the VM with
   `YTP_NETWORK_TESTS=1` and the real exit address.
3. **Ask YouTube directly instead of through the VPN** (`YTDLP_PROXY` empty): works from the home
   line almost always, but YouTube then sees the home address (and the VPN is bypassed for these
   lookups and downloads). A privacy decision for the owner, not a technical default.
4. **Cookies of a Google account** (`cookiesfrombrowser` / a cookie file): this works against the
   check but ties the traffic to a personal account that YouTube can restrict or ban, and puts a
   login into the stack. **Not to be used without the owner asking for it.**
5. A PO-token provider (a separate service next to the app): possible, but a second moving part;
   only if 1 to 2 are not enough.

## Keeping yt-dlp current

YouTube changes its pages often and yt-dlp releases fixes within days. A probe that suddenly fails
with kind `unknown` for every video usually means the pinned version is stale: bump
`yt-dlp==...` in `app/requirements.txt`, run the tests, rebuild (`docker compose build app`).
The update cadence belongs to #30.

## Not covered here

The thumbnail is a YouTube address (`i.ytimg.com`): a browser that shows it contacts YouTube.
Whether the form shows it that way or the app proxies it is a decision for the form (#25).

## Check interval and check time (#79)

How often a feed is looked at, per subscription and server-wide. Channels and podcasts work the
same way; only the limits differ.

| Setting | Values | Where |
|---|---|---|
| **Interval** (`poll_minutes`) | `0` = **paused**, or 15 to 1440 minutes for a channel, **30** to 1440 for a podcast (podcast hosts get the longer minimum, as `PODCAST_POLL_MINUTES` always had) | per subscription: `PATCH /api/subscriptions/{id}` and `PATCH /api/podcasts/{id}`; server-wide: `PATCH /api/settings/defaults` (`subscription_poll_minutes`, `podcast_poll_minutes`) |
| **Check time** (`poll_at`) | optional start time of day `HH:MM`; `""` = none | the same places (`subscription_poll_at`, `podcast_poll_at` server-wide) |
| **Resolution** (`max_height`, channels only) | `0` = best, or 2160, 1440, 1080, 720, 480, 360 | as before (#65); server-wide: `max_height` |

- **Whose value counts:** the subscription's own value; `null` follows the server-wide default;
  the server-wide default is what an admin saved, and until then the value from `.env`
  (`YOUTUBE_MAX_HEIGHT`, `SUBSCRIPTION_POLL_MINUTES`, `PODCAST_POLL_MINUTES`), so an existing install
  keeps working unchanged. A saved default takes effect at once, without a restart. For `poll_at`,
  `""` on a subscription means "no start time" even when the server has one.
- **Who may change them:** the interval and check time of a subscription: followers (and admins)
  whose account may set resolutions (`can_set_resolution`, #65; an admin always may), like the
  resolution. The server-wide defaults: admins only. Everyone signed in can read them
  (`GET /api/settings/defaults`), so the Settings window can say what "server default" means now.
- **Paused (`0`):** the schedule never looks at the subscription and ignores its check time. "Check
  now" still works. Polling is paused for everything by a server default of `0`; a subscription's
  own interval overrides that.
- **Without a check time** a feed is due once its interval has passed since the last check (times a
  fixed per-feed factor between 0.8 and 1.2, so feeds drift apart). A new subscription is checked
  at once.
- **With a check time** the due times are fixed clock times in the server's time zone (the
  container's `TZ`; the API reports it as `timezone`). **Every local day restarts at the check
  time and steps by the interval until the next check time.**
  - Every 6 h from 06:00: 06:00, 12:00, 18:00 and 00:00.
  - Every 24 h from 18:00: once a day at 18:00.
  - Every 5 h from 06:00 (does not divide 24 h): 06:00, 11:00, 16:00, 21:00, 02:00, and then 06:00
    again (the last step of the day is shorter), so a day's times never depend on the day before.
  - A feed is due when such a time has passed since its last check (if several passed, for example
    after a restart, it is checked once). Checking late never shifts the later times.
  - **Daylight-saving days:** the steps are clock steps, so on the days the clocks change the times
    stay 06:00/12:00/18:00/00:00 on the clock. A clock time that does not exist that day (02:30
    when the clocks jump from 02:00 to 03:00) is taken as 03:30; one that exists twice is taken at
    its first occurrence; either way it fires once.
- **After an error** a feed is tried again after 10 minutes (or its interval, if that is shorter),
  with or without a check time.
- **Where the decision lives:** `app/ytp/poll_schedule.py` (`decide()`, a pure function of the
  settings, the last check and "now"); the poller only calls it. The server-wide values are in
  `app/ytp/server_defaults.py` (stored in `app_state`).

## Smart check times (#80)

New videos and episodes should be downloaded soon after they appear, without checking every feed
constantly. Most channels publish at regular times, so the app **learns when** and checks often
around those times and rarely otherwise. It is the default mode (`poll_mode`: `smart`; `fixed`
keeps the interval and check time of #79) for every subscription, new and existing, channels and
podcasts. An admin can change the default and the numbers under *Settings > Experimental*
(`PATCH /api/settings/defaults`), a subscription can choose its own mode in its Settings window.

- **What it keeps:** the publication times of the feed's items (`publish_history`, newest 100 per
  subscription). A podcast feed has them on every poll. A channel's yt-dlp list has none, so the
  first poll asks the channel's RSS feed once for its last 15 uploads (a few weeks of history at
  once, no learning phase); it is asked again after a week only while the history is still thin, and
  a feed that answers 404 is left alone. Times that are only a date (no hour) are not kept.
- **What it learns** (`app/ytp/smart_schedule.py`, plain arithmetic): times of day that lie close
  together form a cluster ("around 17:00"); a cluster is a slot on a weekday when the subscription
  published in it on at least three dates of that weekday (two if it publishes that way on many
  days), on at least half of the dates of that weekday since the slot first appeared, and recently
  (the newest dates count more; one of the last three dates must be a hit). "Tuesday and Friday at
  17:00" is two slots; a channel that changes its schedule loses the old slot after a few misses
  and gets the new one as soon as it repeats. Times are wall-clock times of the server's time zone,
  so 17:00 stays 17:00 across a daylight-saving change. At least 6 publications and a **confidence**
  (the share of recent publications that fell on a slot, within -20/+60 minutes) of 0.6 are needed;
  otherwise the pattern is "not regular" and the interval and check time of #79 are used instead,
  automatically, with no error.
- **When it checks:** inside a **window** from `smart_before_minutes` (10) before to
  `smart_after_minutes` (60) after a slot's time: once as soon as the window begins, then every
  `smart_step_minutes` (5; each feed's step is stretched by a fixed 0 to 25 % so feeds do not fire
  together, never below the step). When the item the window waits for was found (something was
  published since the window began) the rest of that window is checked slowly. Outside windows
  every `smart_base_minutes` (360, spread by 0.8 to 1.2) so off-schedule uploads are still found.
  A paused subscription (0 minutes) is never checked.
- **Politeness:** no feed is looked at twice within 5 minutes (any mode); at most 12 checks per
  rolling minute per poller (channels and podcasts each; a check inside its window comes first, the
  rest wait for the next tick, and the pauses of 3 to 8 seconds between two checks stay); after an
  error the retry waits 10 minutes, then twice as long for every failure in a row, up to two hours
  (also for HTTP 429 and unreachable hosts); a failed check never counts as "found".
- **The decision** is `poll_schedule.decide()` (the same pure function as for #79, now with a
  `Smart` input); the learner is `smart_schedule.learn()` and `windows()`.
- **API:** `poll_mode` on `PATCH /api/subscriptions/{id}` and `/api/podcasts/{id}` (same right as
  the interval); every entry of the lists carries `smart` (`mode`, `regular`, `confidence`,
  `events`, `slots`, `next_window`), see the module description of `subscriptions_api.py`.
- Why polling and not WebSub: push notifications need an address YouTube can reach from the
  internet; this app is LAN-only by design.
