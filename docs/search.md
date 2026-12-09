# The search page (issue #86)

One search field asks several **open, legal** sources at once and shows the hits grouped by source. A
click on a hit starts the download through the pipeline the app already has: a `.torrent` goes
to qBittorrent behind the VPN killswitch, a YouTube video to yt-dlp, a plain file to the
direct-download worker through the VPN proxy. The result lands in the normal Jellyfin libraries.

## The rules

* **Only legal downloads.** Every source is used only for content that may legally be
  downloaded. The one exception to "open, legal sources" is the `piratebay` adapter, added for
  testing the app's limits (see [The Pirate Bay](#the-pirate-bay-testing-only)): it is off by
  default and carries an explicit warning. There is still no Torznab, Jackett or Prowlarr bridge
  and no generic "scrape any address with selectors" adapter.
* **A source is a reviewed code change, never a field in the UI.** Every source is a module under
  `app/ytp/search/adapters/` with a `SourceSpec` (its paperwork, see below) and an entry in
  `ytp.search.REGISTRY`. The page can only switch the built-in sources on and off (admins).
* **Fair towards the sources:** their API, not their HTML; an honest `User-Agent`; a token bucket
  per source; a 10-minute cache; `429` and `Retry-After` are honoured.
* **Hits are untrusted.** The page shows them with `textContent` only. The browser sends
  `{source, item_id}`; the server resolves the download address itself through the adapter and
  checks its scheme and host against the source's `allowed_hosts`. Every request goes through
  `SafeFetcher` ([podcasts.md](podcasts.md#how-feeds-and-files-are-fetched-and-why-that-is-safe)): public addresses only, through
  the VPN proxy, with size and time limits.
* **A stored address is not trusted for being stored.** A torrent that came as a `.torrent` file keeps its
  source's name with the job (`jobs.source = torrent-url:<source>@<address>`); retrying a failed job applies that
  source's `allowed_hosts` to the address and every redirect again, and a source that no longer exists fails
  the retry (409, the job stays failed). Jobs made before the name was stored are retried under the hosts of
  the sources that hand out torrents (#114).
* **The query is never logged.** The log line of a search holds the sources asked, the query's
  length, a `query_tag` (8 hex characters of an HMAC under a random per-process key, so a repeat
  is visible within one run but nothing can be reversed from a log), the number of hits, the
  failed sources and the duration — never the query itself. See [Privacy](#privacy).
* **No new service, no headless browser:** it fits in the app's 1.8 GB.

## Using the page

The page is the fourth view of the app (`GET /search`, the *Suche*/*Search* item in the
navigation) and needs the same login as everything else.

1. Tick the sources to ask. They sit in the collapsible *Quellen* panel (closed at first; the toggle
   is only the word and an arrow, with `aria-expanded`; the arrow turns when it is open; no box, no
   line and no count). On a computer the sources are a wrapping row.
   **Nothing is ticked** for an account that has not searched yet; a search needs at least one
   source: with none ticked the *Suchen* button is off and a line says "Bitte mindestens eine Quelle
   wählen." (#159). A *Alle auswählen* box above the sources ticks every source that can be used
   and unticks them again; it is half-ticked (indeterminate) while only some are ticked and follows
   the single boxes. YouTube and The Pirate Bay are off until an admin enables them. A source an
   admin switched off stays visible but disabled, with "Von der Verwaltung ausgeschaltet" next to
   it; *Alle auswählen* never touches it.
   **The last choice is remembered per account, on the server** (so it follows the user to another
   browser or device): the ticked sources of the last *submitted* search (ticking alone saves
   nothing) are ticked again the next time. A source that was removed or is switched off now is
   dropped from it; a source that is added later starts unticked.
2. Enter a query of 2 to 120 printable characters and submit. The page asks all ticked sources
   at once and **shows each source's hits as soon as that source answers** (#142); the sections
   keep the registry order. While a source is still being asked, its section shows a quiet
   "lädt …" line. A source that is slow, down or refuses us becomes a warning in its own group,
   and the other sources' hits are still shown.
3. The hits are grouped by source; every source is a section separated by a line: a header with the source's name, a
   counter ("10 von 1.234" when the source says how many hits the query has, "10 · weitere
   verfügbar" when only more is known, else just "10", plus a thin progress bar when the total is
   known) and *Alle dieser Quelle auswählen*, then its warning (if it failed), the hits in the
   source's order (a source that dates its hits, like MediathekView, is shown oldest first, so a
   season stands in episode order), and last the *Weitere Treffer laden* / *Alle laden* buttons.
   A hit is one line (#104): checkbox, the title (cut with an ellipsis, the whole title as a
   tooltip), size, duration and date in small type, a link when the source has a page on one of
   its allowed hosts (opens in a new tab), and *Herunterladen*. On a computer the row is at most
   about 30 % taller than its checkbox; on a phone or any touch screen the checkbox and the button
   are real 44 px targets and the small line goes under the title. No hit carries a licence
   (#121): the app is private and every user knows the downloads are private copies (#102).
   **More hits (#102, #142):** the first answer shows **10** hits per source and its section ends
   with *Weitere Treffer laden* (**+25**) and *Alle laden* (the next slices one after the other,
   with progress and a *Abbrechen* button; the server paces the source requests by its rate
   limit). The source itself is asked for a whole 50-hit page and the server caches it; 10 and +25
   are slices of that cache, so a +25 costs no new source request. YouTube is the exception: its
   first request is `ytsearch10`, the next larger ones ask for 50 and then 100. At most 500 hits
   per source and search are loaded (YouTube and The Pirate Bay: 100; the first because that is
   all `ytsearchN` gives, the second because apibay has no paging); at the cap the group says so
   and asks to narrow the search. *Alle auswählen* takes every hit loaded so far.
4. Click *Herunterladen* (or the picture's icon): the **download dialog** opens (#140; the one
   window of the input page, see [design.md](design.md#the-dialog-140)). The target list and the
   metadata fields are in it, not on the page. Choose the target that fits the result (movies,
   series, audiobooks or music for a torrent; also video for a direct file; video or music for
   YouTube) and check the prefilled metadata fields (title/year, author/title, artist/album,
   season/episode or channel). Confirming queues a job and shows its number in the hit's row; if the
   same result is already queued, the page shows that job instead of queueing a second one.
   **A selection** (the checkboxes, *Alle auswählen*, *Alle dieser Quelle auswählen*) shows the
   floating button *Herunterladen (n)* at the bottom right, which opens the same dialog: one
   section per kind of download (torrents, direct files, YouTube videos), each with its own target
   list and the optional fields once for the whole section (empty = each hit's own suggestion).
   The hits are sent one by one, with the progress in the dialog and a result line on every row;
   if one fails, the dialog stays open with the summary and the failed hits. What is sent is
   exactly what the inline editor and the bulk bar sent before (`POST /api/search/download`, one
   body per hit; a test compares them with the old merge of the shared and the own values).
   A direct download is exactly one episode, so for the target *series* its field reads
   *Folge (Nummer)* and an empty one is refused (only a torrent may name a whole season). The
   MediathekView adapter fills season and episode from the title where it says them (`S01E03`,
   `S05/E02`, `Staffel 2, Folge 5`, `Folge 3`, `Teil 3`, `(3/8)`; season 1 when only the episode
   is named, nothing when no pattern matches).
   **Numbering a season (#101):** when several direct hits are ticked with the target *series* and
   some have no episode number, *Fehlende Folgen durchnummerieren* appears. It numbers those hits
   by broadcast date, oldest first, from the chosen first number, in the chosen season. The
   numbers show up in a list of the numbered episodes in the dialog and can be changed there;
   nothing is sent until the dialog's *Herunterladen (n)* is pressed. A number that is already there (from the title or typed)
   is never changed, and numbers that other hits of the season hold are skipped. If an episode is
   still missing when sending, the message names the hit and says that Mediathek episodes need a
   number. The job list tells the episodes apart (`Direct - <show> S01E03`).
   **A hit that was downloaded before** (its job is `done`) is not skipped silently (#138): one hit asks
   "Already downloaded. Download again?" in the same dialog; a selection is sent as always and then
   asks **once** for all such hits ("3 of them already downloaded: download again?"). Yes sends exactly
   those again with `"redownload": true`, No leaves "Already downloaded (job #N)" on their rows. It
   is the same for every kind: torrents, files, YouTube videos and podcast episodes. See
   [docs/app.md](app.md#download-again-issue-138) for what the server does, and for the file and
   torrent rules.
   **A single YouTube video** also offers its channel (#144): the dialog has the checkbox "Subscribe to
   the channel" with its options and "Load whole channel", or says "Channel already followed" (with the
   run of the back catalogue, or the whole-channel choice when there is none). The order is the video
   first, then the subscription, then the question of #137 in the same dialog; the page names the
   hit, never the channel (the hit view carries `subscription_id` for a followed channel, not its id).
   If the subscription fails after the video was queued, the video stays and the hit's line says both
   ("queued (job #N) Subscribing did not work. <reason>"). A selection of several videos has no
   subscription; the row's own "Subscribe to channel" action stays as it was.
5. The rest runs like every other download: a torrent goes to qBittorrent behind the killswitch, a
   YouTube video to yt-dlp, a direct file to the DirectWorker. The job list shows progress and a
   failure shows its reason. The result is filed into the normal Jellyfin library.

## Settings

`SEARCH_SOURCES` and `SEARCH_DIRECT_MAX_GB`, see [configuration.md](configuration.md#search-searchmdsearchmd).
An admin can switch a source on or off on the settings page (*Settings > Search & sources* for the
sources that are on by default, *Settings > Experimental* for the ones that are off by default,
currently YouTube and Pirate Bay) or with
`PATCH /api/settings/search` (`{"source": "...", "enabled": true}`); the choice is kept in the
database (`app_state`, key `search.<name>.enabled`) and wins over `.env`.

## The sources

The registry holds #92 Internet Archive, #93 MediathekView, #94 YouTube (off by default),
#98 LibriVox, #99 Wikimedia Commons, #136 Podcast Index (needs an API key) and The Pirate Bay
(testing only, off by default). This table lists every merged adapter.

| Name | What | Legal basis | Download kind |
|---|---|---|---|
| `internet_archive` | Internet Archive (`archive.org`): films and audio from its JSON API | The licence the uploader states in the item metadata; the hit does not carry it (#121) | torrent, direct |
| `mediathekview` | MediathekViewWeb: programmes the public broadcasters offer in their media libraries (ARD, ZDF, MDR, NDR, WDR, BR, PHOENIX, SR, …) | Freely offered public broadcasts; a private copy for personal use under § 53 UrhG, only for the owner's private Jellyfin server | `direct` |
| `youtube` | Public video search through yt-dlp's `ytsearchN:`, at most 100 hits (off by default) | Standard YouTube licence; public search results only | `youtube` |
| `librivox` | LibriVox: public-domain audiobooks read by volunteers, through its JSON API | LibriVox releases every recording into the public domain; the hit carries no licence (#121) | torrent, direct |
| `wikimedia_commons` | Wikimedia Commons: freely licensed video and audio files through the MediaWiki API | Free licences, one per file; the app does not read or carry them (#121) | `direct` |
| `podcastindex` | Podcast Index (`podcastindex.org`): shows and their episodes through its JSON API, **needs the owner's API key** (#136) | An open directory of public podcast feeds; subscribing and downloading use the show's own feed, not a file from the directory | `podcast` (subscribe, per-episode download) |
| `piratebay` | The Pirate Bay, through the JSON API its own front end uses (`apibay.org`); **testing only, off by default**; optional 2:3 TMDb posters with `TMDB_READ_TOKEN` (#145) | **None stated.** Only content that may legally be downloaded (free software, public domain, Creative Commons) may be fetched — see the warning below | `torrent` (magnet) |

LibriVox's API has a documented `id` lookup, so `resolve()` asks for the single record again
instead of keeping search hits in memory; the Archive BitTorrent built from the record's
`url_iarchive` is preferred, and only a book with exactly one section and no Archive identifier
falls back to a direct audio file.

MediathekView publishes no API terms, so its adapter limits itself: one request per second
(`SourceSpec.rate_limit_per_second` and `burst`) and the service's ten-minute result cache. The
download address must come from the broadcasters' pages or CDNs named in the spec's
`allowed_hosts`; any other host is refused with its name in the message and a warning in the log,
so the list can be extended by a reviewed merge request.

Wikimedia Commons is asked through its MediaWiki API only, with one request per second and
`burst=1`; search and resolve never run in parallel. The only download host is
`upload.wikimedia.org` — a file served from anywhere else is skipped in the list and refused when
a download is prepared (the description pages on `commons.wikimedia.org` are not download
addresses). The adapter asks for `extmetadata` neither in search nor in resolve (#121).
The API's `thumburl` has its own, separate check (#141): https, no login, and exactly
`thumb.wikimedia.org` (where Commons serves its resized pictures since 2026) or
`upload.wikimedia.org` (the older form); no wildcard on `wikimedia.org`, and it never goes through
the download-host check. A refused thumbnail only means "this hit has no picture": the hit stays,
and the search logs one INFO line (hosts and number of hits), never one WARNING per hit. For a
sound file the API answers with Commons' generic file-type icon
(`commons.wikimedia.org/w/resources/assets/file-type-icons/...`), which is no picture of the file:
no thumbnail, no log line.

### Podcasts in the search (#136)

A hit of the `podcastindex` source is a **show** (hit kind `podcast`), with its artwork, author,
number of episodes, last update and a description. It cannot be selected or downloaded as a file.
Its actions are **Subscribe** (and "Subscribed" when the account follows it already) and
**Episodes**; a YouTube video hit also gets **Subscribe to channel**. Both Subscribe buttons open
the download dialog's podcast or channel variant (the same fields and request code as the input
page; the channel one has the resolution, the older videos and *Gesamten Kanal laden* too), and
an episode's icon opens the dialog for that one episode (#140).

* **The key.** The API wants a key and secret that the owner registers at podcastindex.org and
  enters as `PODCASTINDEX_API_KEY` and `PODCASTINDEX_API_SECRET` in `.env` (see
  [configuration.md](configuration.md)). Without both, the source is listed as unavailable
  ("API key missing"): greyed out on the search page and in the admin's source list, never asked,
  not switchable (`PATCH /api/settings/search` answers 409 with the reason) and no error; the app
  starts as usual. The values live in `Settings` with `repr=False`, are only in the request
  headers and never in a log, an error, a message or a test (tests use made-up values).
* **The headers.** `X-Auth-Date`, `X-Auth-Key` and `Authorization` (SHA-1 of key + secret + date)
  are handed to `SafeFetcher` as `extra_headers` **bound to the exact host `api.podcastindex.org`
  over https**: any other host, a redirect target included, gets none of them.
* **Nothing from the browser.** The page names a hit by `{source, item_id}`. The feed address, the
  channel id and an episode's guid and file are kept server-side (`SearchService.hit_index`, like
  the thumbnail addresses, one hour) and looked up again; an unknown or forgotten hit is a 404.
  `POST /api/search/subscribe` ends in the same functions as the subscription pages
  (`podcasts_api.subscribe_podcast`, `subscriptions_api.subscribe_channel`): the same options,
  limits, followers and errors, and the feed is read through the podcast feed client
  (`SafeFetcher`, the existing feed checks). Whether the account follows a hit is added to the
  answer per request, because the cached hits are shared between accounts.
* **Episodes.** `POST /api/search/episodes` lists the newest 5, then 20 per request, at most 100
  of a show (the directory has no offset: the adapter asks for `offset + limit` and keeps the
  tail), through the source's token bucket and a ten-minute cache. An episode is downloaded with
  `POST /api/search/episode-download`, which reads the show's feed itself and picks the episode by
  the app's own `episode_key`, so an episode that the input page or a subscription queued is a
  duplicate here too, and one the feed no longer lists is a clear 404.
* **Artwork from any host.** A show's artwork lives on the show's own host or CDN, so no list of
  `thumbnail_hosts` can name them. This one source therefore has `thumbnail_any_host` (a reviewed
  exception: `SourceSpec` refuses the flag for any other source name, and the registry test pins
  it). It is acceptable for the same reason the subscription logos of #133 are: those already come
  from arbitrary feed hosts through the same `SafeFetcher`. The fetch is https only, public
  addresses only (checked again on every hop), at most three redirects, 512 KB and magic bytes,
  over the same egress as the podcast feeds, and it carries no credentials or cookies.
* **The recorded answers** under `tests/fixtures/search/podcastindex/` are written by hand from
  the documented shapes (recording needs the key); `scripts/dev/record_search_podcastindex.py`
  replaces them with real ones when the owner runs it with his key.

### The Pirate Bay (testing only)

> **⚠️ WARNING: only download content from The Pirate Bay that you are legally allowed to
> download** — Linux and other free-software images, public-domain films and recordings,
> Creative-Commons works. The site states no licence for anything, so the app cannot check it,
> and the page shows no licence for any source (#102): the only warning on the page is the
> source's label "The Pirate Bay (nur legale Inhalte!)". Check every hit by hand before
> *Herunterladen*.
> BitTorrent always uploads while it downloads, so fetching a copyrighted work means
> distributing it. In Germany that regularly leads to expensive cease-and-desist letters
> (Abmahnungen), even when the VPN killswitch fails for only a moment.

The adapter (`app/ytp/search/adapters/piratebay.py`) exists to test where the search pipeline's
limits are. It is **off by default**; switch it on with `SEARCH_SOURCES=...,piratebay` or the
switch under *Settings > Experimental* (`PATCH /api/settings/search`).

* **Search:** `GET https://apibay.org/q.php?q=<query>&cat=` answers with up to 100 torrents at
  once (no paging); the adapter cuts the requested page out of that answer (`max_hits` = 100) and
  keeps a query's parsed answer in memory for ten minutes, so paging asks the API only once. An
  empty search answers with one placeholder (`id "0"`, "No results returned") that is dropped.
* **Resolve:** `GET https://apibay.org/t.php?id=<id>` after a restart; a hit still in the
  recent-search memory is resolved from its raw search entry, so a bulk download does not make
  one request per hit. The magnet link is built in the adapter from the validated 40-hex
  `info_hash`, the sanitised name and a fixed tracker list, then checked again by
  `check_plan()` (`infohash_from_magnet`). From there it runs like any magnet job.
* **Library:** the API's category suggests the target (1xx music/audiobooks, 201/207/211 movies,
  205/208/212 series; an `SxxEyy` in the name means series). Year, season, episode and
  artist/author are prefilled from the name where it allows; the user checks them before the
  download.
* **Fairness:** one request per second, burst one, the ten-minute cache, an honest User-Agent.
  apibay sits behind Cloudflare and can answer `429` for the shared VPN address. The adapter then
  sets an app-wide cooldown (`Retry-After` when present, at least 30 seconds, at most an hour);
  cached queries keep working, uncached searches and resolves say "try again in N seconds"
  instead of sending another request.
* **What does not go through the VPN:** the torrent itself always does (qBittorrent lives in
  gluetun's network). The search request goes through `PODCAST_PROXY` like every source's; with
  that value empty it goes out directly, which is accepted for this source. The host name
  `apibay.org` is looked up by the app's own resolver, outside the VPN, and the link to a hit's
  page opens `thepiratebay.org` in the user's own browser.
* **Fixtures:** `tests/fixtures/search/piratebay/` holds the recorded answers for the legal query
  "big buck bunny" (2026-11-14) and the hand-written hostile answer; re-record them with
  `scripts/dev/record_search_piratebay.py`.

## The page

`GET /search` is a view of the one page (like `/dashboard`). It shows the query field, the
sources from `GET /api/search/sources` (a source an admin switched off stays visible but greyed
out with the reason; the ones in `last_selected` are ticked, #159) and the hits of every switched-on source. A hit is rendered with
`textContent` only; its source link is shown only when the address is `https` on one of the
source's `allowed_hosts` (and then with `rel="noopener noreferrer"`). A failing source is a
visible warning in its own group, next to the other sources' hits.

The Download button opens the download dialog with the metadata fields (title/year, author/title,
...) prefilled from the hit's `suggested_metadata` (`static/search_dialog.js`); confirming sends
`{source, item_id, target, metadata}` to `POST /api/search/download`. The browser never sends a
download address. Changes to `static/search.js` keep the CSP (`script-src 'self'`, no inline
code) as it is.

## The status of a downloaded hit (#158)

Once the download dialog has queued a job, the hit's row shows its state (a sliding bar while it
starts, the progress while it runs, "Already downloaded" when it is done, the reason and "Try again" when
it failed); a season group shows a summary and each episode its own state. There is no tracking path of
its own: the job comes from the answer the page already polls (`GET /api/jobs`, every 5 s, own jobs only),
and the dialog tells the row which job id it got. While a hit is queued or running the poll asks for the
200 newest jobs instead of 50; a job that has dropped out of the answer is shown as nothing, never as
"queued". The look and the one new motion are in [design.md](design.md#download-status-under-a-search-hit-158).
The status is not remembered over a new search or a reload (the "already downloaded" mark of #138/#150
covers a repeated search). The popup's tiles (#150) have no bar.

## The channel popup (#150)

The channel name of a YouTube hit opens a popup with every video of the channel as tiles (thumbnail,
title, duration, date), newest first. The design is in [design.md](design.md#the-tile-grid-the-channel-popup-150);
the rules of the listing in [youtube.md](youtube.md#the-channel-popup-150).

* **Route:** `POST /api/channel/tiles` `{subscription | source + item_id, tab, offset, limit}`; the page
  names the channel by a subscription it follows (an admin: any) or by a hit of a recent search, never by
  a channel id. A tile is a hit of the search (the same fields) plus `views`, `approx`, `live` and the
  `state` (`done` / `active`, #138), so it goes into the one download dialog (#140) unchanged: the
  downloads use `POST /api/search/download` with the checks of every search download.
* **Pictures** are the search's own `/api/search/thumb`: each tile's picture address is rebuilt from its
  validated video id and put into the search's thumbnail index (only an https address on the source's own
  thumbnail hosts is kept; a tile never widens them). The browser fetches nothing from YouTube.
## The episodes of a season, grouped (#149)

A search for a series finds the same episodes in many releases. The server recognises, per hit,
which series, season and episode(s) its title names, and the page groups them.

* **One parser, server side:** `ytp/search/episodes.py` (`recognise`, `for_hit`). It reads `S01E03`,
  `s1e3`, `S1 E3`, `S01.E03`, a double episode (`S01E03-E04`, `S01E03E04`, a range `S01E03-E05`),
  `1x03`, `Staffel 1 Folge 3` / `Season 1 Episode 3` and a whole season (`S01`, `Staffel 1`,
  `Season 1 Complete`). It does not read a resolution (`1080p`, `1920x1080`), a codec (`x264`), `S1`
  inside a word, a year or a film called "Episode 1" (an episode number needs a season). The series
  name is the text before the marker (separators to spaces, brackets, a trailing year and release
  tags removed); its `key` ignores case, accents and punctuation. For a hit that suggests a series
  its `suggested_metadata.title` is the name (what the download dialog uses already), and the
  adapter's own season and episode fill in when the title says none (Mediathek's `Folge 3`).
* **Which hits:** only `torrent` and `direct` hits that suggest `series` or `movies` (The Pirate Bay,
  MediathekView, the Internet Archive, ...), never a YouTube video, a podcast or a sound file. The
  hit view gets `episode: {series, key, season, episodes, pack}` only when the title is recognised;
  the organizer's file parser and the adapters' own metadata are unchanged.
* **Groups** (`Logic.searchSeasons`, in the page): inside ONE source, two or more hits with the same
  key and season form a group, "X · Season 1 · 10 episodes" (a pack in it is told by its own "Complete season" line).
  One hit stays a plain row; hits that are no episodes keep exactly their order; the group sits where
  its best-ranked hit was. Inside: the pack first ("Complete season"), then the episodes by number,
  several releases of an episode side by side in the source's order. A row inside a group drops the
  series name the header says ("S01E02 HD"), so a phone shows the part that differs; the whole title
  stays its tooltip and accessible name, and a title that does not start with the name is kept whole. More hits (paging, streaming)
  re-run the grouping, so a group grows; its selection and open state stay.
* **Select the season:** the group's box picks ONE release per episode (the first in the source's
  order; a double episode covers both numbers and is only taken beside single releases when no
  other release of that number exists). The pack is never part of it; every row stays pickable.
* **The download dialog** is filled from the recognition: for a series hit the show name, the
  season and, for a single episode, its number, whatever the source's own metadata left empty; the
  person can change each of them.

## Thumbnails (issue #135)

A hit of a source with pictures (YouTube, Internet Archive, Wikimedia Commons, LibriVox) is shown
with a 16:9 thumbnail, the duration as a badge on it, a download icon over it and a description
of at most two lines; the other sources look as before (layout: [design.md](design.md)). The
Pirate Bay's optional TMDb picture is the one 2:3 poster form instead. The
Pirate Bay adds a 2:3 TMDb poster only when the owner sets `TMDB_READ_TOKEN`
([below](#tmdb-posters-for-the-pirate-bay-145)); without it the source stays compact. How it
works, and why it is safe:

* The adapter sets `SearchResult.thumbnail_url` (server only; plus `description`, plain text of at
  most 300 characters, markup stripped by `clean_description`). The page is only told
  `thumb: true`. YouTube: `https://i.ytimg.com/vi/<id>/mqdefault.jpg`, rebuilt from the validated
  video id (the extractor's own URLs are never used). Internet Archive and LibriVox (through the
  Archive identifier of the book): `https://archive.org/services/img/<identifier>`. Wikimedia
  Commons: the API's `thumburl` (`iiurlwidth=240`; a sound file's is a generic icon, so it has none). MediathekView has no
  thumbnails; no page is ever scraped for an image.
* Each spec lists its own `thumbnail_hosts` (a host and its subdomains, like `allowed_hosts`:
  `i.ytimg.com`, `archive.org` because its image service redirects to a numbered server,
  `thumb.wikimedia.org` and `upload.wikimedia.org` (#141), and `image.tmdb.org` for the optional
  TMDb posters). An address off that
  list, not https or with a login in it is dropped when the hit is listed, and every redirect hop
  of the fetch is checked again.
* The browser loads only `GET /api/search/thumb?source=&item_id=` (signed-in accounts, like the
  search). The server looks the address up in the index of the hits of recent searches
  (`ThumbIndex`, 5000 entries, one hour); a hit it did not list lately, an unknown source, a
  refused host and a broken or unusable picture are all a `404` (the page shows a placeholder of
  the same size with the icon; the reason is logged at INFO with the source, never the address's
  query string or any search term); too many fetches at once is a `503`. The CSP stays as it is.
* The fetch goes through `SafeFetcher` with the source's own User-Agent and over the egress of
  that source's search (YouTube through `YTDLP_PROXY`; with a socks5 proxy, which `SafeFetcher`
  cannot use, YouTube simply has no thumbnails). At most **512 KB**; PNG, JPEG or WebP decided by
  the first bytes (the check of the subscription logos, `ytp.logos.sniff_image`), never by the
  server's Content-Type; the answer carries `X-Content-Type-Options: nosniff` and
  `Cache-Control: private, max-age=86400`.
* **Load.** `loading="lazy"` on every picture, at most **8 fetches at the same time** server-wide
  (#142: Google's image CDN answers a YouTube picture in about 0.2 s and allows 10 per second), and
  a token bucket of its own per source (`thumb_rate_limit_per_second`: YouTube 10, Internet
  Archive and LibriVox 2, the other sources 4) that is not the search's bucket: a page of pictures
  never delays a search. A request waits at most 10 seconds for a slot or a token, then `503`.
* **Prewarm (#142).** As soon as a source's first slice of 10 hits is known, the server asks the
  thumbnail cache to fetch those ten pictures in the background. The warmer has one thread, skips
  a picture that is already on disk, and waits while a browser request is running, so the browser
  is always served first. Nothing outside the first ten shown hits is pre-warmed.
* **Fade-in (#142).** A picture fades in over 180 ms when it has loaded; the box keeps its fixed
  size, so the row never shifts. `prefers-reduced-motion: reduce` turns the fade off.
* **Disk cache** under `/config/cache/thumbs/` (never `/tmp`: that is a tmpfs inside the
  container's memory limit): one file per hit, named by a SHA-256 of source and item id, 24 hours,
  at most 200 MB in total, the oldest first out; written atomically, removed when expired,
  checked again when read. A folder that cannot be written only means no cache.

## TMDb posters for The Pirate Bay (#145)

The Pirate Bay's JSON answer carries no picture address, but often a title, a year and an IMDb id.
When the owner sets a TMDb API Read Access Token (v4) as `TMDB_READ_TOKEN`, the adapter writes a
server-side `ThumbnailRef` for film and series hits; the picture is looked up lazily, when the
browser asks `/api/search/thumb` (or the first ten are pre-warmed). The search itself makes no
TMDb request, and without the token no ref is kept, no `thumb` is set and the source keeps its
compact rows.

* **Lookup.** A valid IMDb id goes to
  `GET https://api.themoviedb.org/3/find/{id}?external_source=imdb_id`; if TMDb does not know
  that id yet, the title search below is tried as a fallback. A film is looked up with an exact
  normalised title and its parsed year (`/3/search/movie` with `year`), falling back to an
  unfiltered title search when the year filter finds nothing (the score still rejects a film
  more than one year away). A series is looked up by title (`/3/search/tv`); the parsed year
  is a ranking hint, not a filter, because a release name often carries an episode's air year.
  The score accepts an exact title, or a title with only an extra suffix/country marker
  ("The Office" / "The Office US"), and otherwise leaves the hit without a poster. TMDb's
  popularity order is never trusted on its own: "Scrubs" picks the 2026 show when the release
  name says 2026, not the more popular 2001 one.
* **Image.** Only TMDb's `poster_path` is used, after a leading `/`, a safe filename shape and no
  `..`/`//`/query/fragment have been checked. The URL is built here:
  `https://image.tmdb.org/t/p/w342<path>`; a URL returned by the API is never fetched. The image
  goes through `SafeFetcher` like every other thumbnail (https, public addresses, 512 KB, magic
  bytes, redirects checked), and `image.tmdb.org` is in the source's `thumbnail_hosts`.
* **Credentials.** The token is sent only as `Authorization: Bearer …` to exactly
  `api.themoviedb.org` on https, via `extra_headers`/`extra_headers_host`; every redirect would
  lose it, and the API request is made with `max_redirects=0`. It is never in a URL, a log line,
  a warning, a `repr` or `summary()`. The API has its own token bucket (about 5 requests/s), a
  24 h positive cache, a 10 min negative cache, a 5 min pause after 401/403 and a 60 s pause after
  429; network errors are not negatively cached. A single-flight map keeps prewarm and the
  browser from asking twice.
* **Privacy.** For a visible hit, TMDb receives its IMDb id or its title and year — never the
  search query as such, and nothing is logged with either. The token belongs in `.env` and is
  never shown in the app.
* **Attribution and terms.** The search page shows the local TMDb logo and the required notice in
  German and English whenever a selected source can serve TMDb pictures. TMDb content is cached
  for less than six months (24 h images, 24 h positive/10 min negative lookups). The poster is an
  enrichment, not a statement about the download's legality: the warning on The Pirate Bay source
  remains unchanged.

## How a search runs

1. **The page uses a stream.** `POST /api/search {query, sources?}` with
   `Accept: application/x-ndjson` answers one JSON object per line: first
   `{"type":"start","sources":[...],"offset":0,"limit":10}`, then one
   `{"type":"source","source","results","more","capped","total","warning"?}` for each source as
   soon as it answers, then `{"type":"done","results","failed"}`. The page shows the section at
   once. A client that does not ask for NDJSON gets the older one-answer JSON with 50 hits per
   page and `page` (`{"mediathekview": 2}`; whole numbers 1 to 10); that path is kept for
   non-page clients. The query is 2 to 120 printable characters; a bad query, source, page,
   offset or limit is a `422`. An empty `sources` list is a `400` ("pick at least one source"; leave
   `sources` out for every switched-on source). The sources of an accepted search (not of a slice)
   are saved as the account's last choice (#159): `accounts.search_sources`, a JSON list of
   registry names, read back as `last_selected` (only names that are still switched on, in the
   registry's order; `[]` before the first search) in `GET /api/search/sources`. No separate
   endpoint: it is the search's own same-origin POST.
2. **More hits are slices of the same search.** `POST /api/search/slice {query, sources?,
   offset, limit}` (`limit` 1 to 50) answers the JSON shape with `results`, `warnings`,
   `sources`, `more`, `capped` and `total` for that slice. The page asks for 25 after its 10.
   A slice of the same query is part of the same search and is allowed while its stream runs; a
   search with another query answers `429`. A non-YouTube source is asked for a whole 50-hit page
   (`offset` 0, 50, ...), cached; 10 and every +25 are cut from that cache and never ask the
   source again. YouTube asks 10 first, then 50 and 100 (`YOUTUBE_SLICES`), so it is not asked
   more often than before.
3. The service asks every switched-on source in its own thread, each with a 15-second deadline
   (`ytp.search.service`). A source that is slow, down or refusing us becomes a warning; the hits
   of the others are shown anyway. Each source's adapter answers one whole page with its API's own
   paging: MediathekView `offset`/`size`, Internet Archive `page`/`rows`, LibriVox
   `offset`/`limit`, Wikimedia Commons `gsroffset`/`gsrlimit`, YouTube `ytsearchN` (the tail of
   the list); The Pirate Bay has no paging API, so the adapter caches the one answer and cuts
   the page out of it. The adapter says whether a next page exists (`SearchList.more`), because
   only it knows which entries of the answer it could use; a plain list means "a full page may
   be followed by another".
4. Whole source pages are cached for 10 minutes (at most 200 entries, keyed by a hash).
   `total` (#104) is passed through from the source that says it: Internet Archive
   `response.numFound`, MediathekView `queryInfo.totalResults`, Wikimedia Commons
   `searchinfo.totalhits` (asked for with `gsrinfo` in the same request); the other sources do not
   say. No request is ever made just to count. Every source request takes a token of its bucket,
   so a source with one request per second sees one request per second.

## Privacy

The search term is never logged and never stored. The log line of a search holds the sources
asked, the query's **length**, an 8-hex-character `query_tag`, the number of hits, the failed
sources and the duration — never the query itself. The tag is an HMAC-SHA256 of the query under a
random key made when the service starts and never written anywhere: within one run the same
query has the same tag, so repeats are visible, but the tag cannot be turned back into a query.
The in-memory answer cache is keyed by a SHA-256 of (source, casefolded query, limit, offset) and is not
persisted. The browser sends the query only in the POST body to this app, never in a URL, and the
page loads no third-party script. The query does go to the source APIs that are asked; that is
what searching them means.

A thumbnail is loaded from this app too: the browser asks `/api/search/thumb` with the same
`{source, item_id}` and never loads a picture from a source's own host. The log of a thumbnail has
the source and the reason, never the address's query string and never a search term.

The browser never sends a download address. It sends `{source, item_id}`; the server resolves the
address through the adapter and checks it against the source's `allowed_hosts` before anything is
fetched. A direct job stores that resolved address, but the DirectWorker checks it again with the
current registry before the fetch — a stored address is not trusted for being stored.

## Limits

* The query is 2 to 120 printable characters (control characters and newlines are refused).
  The page shows 10 hits per source first, then 25 per *Weitere Treffer laden*; a source request
  is still one 50-hit page (YouTube: 10, then 50 and 100), and a source gives at most 500 hits per
  search (`MAX_HITS`; YouTube and The Pirate Bay 100). Every source has 15 seconds per request
  (plus one second of grace); a source that misses it becomes a warning, the other sources' hits
  are returned.
* Every source is asked at the rate in its `SourceSpec` (currently one request per second, burst
  one); the same bucket is taken for a download's `resolve()`, so a page cannot bypass it.
* Answers are cached for 10 minutes, at most 200 (source, query) pairs. Thumbnails: 512 KB per
  picture, 8 fetches at the same time, YouTube at 10 per second, 24 hours and 200 MB on disk (see
  "Thumbnails").
* One search per account runs at a time; its +25 slices belong to that search and are allowed
  while it runs. A second search of the same account answers `429`. At most two download
  resolves run at a time for one account; a third answers `429`.
* A direct download is at most **`SEARCH_DIRECT_MAX_GB` = 90 GB** by default (1 to 2000 GB, set
  in `.env`), has 4 hours and needs at least 1 GiB free on the media volume. Only `video/*`,
  `audio/*` and `application/octet-stream` answers are accepted; an HLS/DASH playlist is refused.
* Torrents and YouTube downloads keep their existing limits ([youtube.md](youtube.md)).

## How to add a source

1. Read the rules above and the checklist below. If the source has no API, or downloading from
   it is not clearly legal, stop here.
2. Write `app/ytp/search/adapters/<name>.py` with a `SourceSpec` (every field filled: name, label,
   homepage, API documentation, legal basis, terms, rate limit, user agent, allowed hosts, kinds,
   default target) and a class with `search(query, limit, deadline)` and
   `resolve(item_id, deadline)` (`ytp.search.base.SourceAdapter`). `resolve()` validates the
   `item_id` again and returns a `DownloadPlan` whose address the server checks against
   `allowed_hosts`. All HTTP goes through the `SafeFetcher` the adapter is given. A source with
   pictures also sets `thumbnail_hosts` (and `thumbnail_url` on its results, built from the
   validated id or taken from an answer field that is checked against those hosts); without
   `thumbnail_hosts` it has none.
3. Register it in `ytp.search.REGISTRY`.
4. Record real answers **once** with a small script under `scripts/dev/` into
   `tests/fixtures/search/<name>/`, including a hostile one (see below). CI never uses the
   network.
5. Write the tests: the fixtures, the rate limit, the hostile fixture, an `item_id` that is
   refused, a `DownloadPlan` on a wrong host that is refused.
6. Add the row to the table above and open the merge request with the checklist filled in.

### Recording fixtures

The unit tests never touch the network: every adapter reads recorded JSON from
`tests/fixtures/search/<name>/`, one folder per `SourceSpec.name` (see
[tests/fixtures/search/README.md](../tests/fixtures/search/README.md)). A source's answers are
recorded once, by hand, with a development script under `scripts/dev/` — for example
`record_search_fixtures.py` (Internet Archive), `record_search_librivox.py`,
`record_search_mediathekview.py`, `record_search_youtube.py`,
`record_search_wikimedia_commons.py` and `record_search_piratebay.py`. Run the script from the repository root with the app's
virtualenv and with the network allowed. Each script's docstring says what it writes and where —
typically `search.json`, one or more `resolve_*.json` answers for the id lookup and a
hand-written `hostile.json`. Re-running a recorder is a deliberate, reviewed act: the changed JSON
shows up in the diff and is committed with the adapter. The hostile fixture is hand-written on
purpose — markup in a title, an address on a host that is not allowed, missing or wrongly typed
fields, oversized and non-UTF-8 values — and every such answer must be skipped or refused.

## Reviewer checklist

Every merge request that adds or changes a source answers each point, in the description:

- [ ] The legal basis is stated in the `SourceSpec` and linked (the source's own terms or
      licence page).
- [ ] The adapter uses the source's API, not its HTML pages (no scraping).
- [ ] The `User-Agent` is honest: it names this project and a way to reach the owner.
- [ ] The rate limit is implemented through the service's token bucket and tested.
- [ ] `allowed_hosts` is minimal: only the hosts downloads really come from.
- [ ] If the source needs an API key: it is read from `Settings` (`repr=False`), the source is
      unavailable without it, the credentials are only sent through `extra_headers` bound to the
      API's exact host, and no test, log or message holds a real value.
- [ ] If the source has thumbnails: `thumbnail_hosts` is minimal and exact, the address is built
      from the validated id or checked against it, and no page is scraped for an image.
- [ ] If the source names a lazy `thumbnail_provider` (#145): the provider is known, the ref is
      validated, the token is bound to the provider's exact API host, no title/query/token is
      logged, and the required attribution is on the page.
- [ ] Fixtures are recorded with a script under `scripts/dev/`; no test uses the network.
- [ ] No credentials, no bypassing of access controls (no login, no cookie tricks, no paywall).
- [ ] The adapter pages through the source's own API (`offset` of a whole page) and says in
      `SearchList.more` whether a next page exists (and `SearchList.total` how many hits the query
      has, only when the answer says so: no extra request to count).
- [ ] There is a test with a hostile fixture (markup in a title, a download on a wrong host).
