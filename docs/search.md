# The search page (issue #86)

One search field asks several **open, legal** sources at once and shows the hits in one list. A
click on a hit starts the download through the pipeline the app already has: a `.torrent` goes
to qBittorrent behind the VPN killswitch, a YouTube video to yt-dlp, a plain file to the
direct-download worker through the VPN proxy. The result lands in the normal Jellyfin libraries.

## The rules

* **Legal sources only.** No adapter for a piracy site or indexer, no Torznab/Jackett/Prowlarr
  bridge, no "scrape any address with selectors". Blender's open movies and Linux ISOs were
  considered and dropped (no API; no matching library).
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
* **The query is never logged.** The log line of a search holds the sources asked, the query's
  length and a `query_tag` (8 hex characters of an HMAC under a random per-process key, so a
  repeat is visible within one run but nothing can be reversed from a log), nothing else.
* **No new service, no headless browser:** it fits in the app's 1.8 GB.

## Settings

`SEARCH_SOURCES` and `SEARCH_DIRECT_MAX_GB`, see [configuration.md](configuration.md#search-searchmdsearchmd).
An admin's on/off switch per source is kept in the database (`app_state`, key
`search.<name>.enabled`) and wins over `.env`.

## The sources

The registry holds #92 Internet Archive, #93 MediathekView, #94 YouTube (off by default),
#98 LibriVox and #99 Wikimedia Commons. This table lists every merged adapter.

| Name | What | Legal basis | Download kind |
|---|---|---|---|
| `internet_archive` | Internet Archive (`archive.org`): films and audio from its JSON API | The uploader's licence in `metadata.licenseurl`/`rights` is shown with each hit; items without a CC/public-domain statement are marked "Lizenz unbekannt" | torrent, direct |
| `mediathekview` | MediathekViewWeb: programmes the public broadcasters offer in their media libraries (ARD, ZDF, MDR, NDR, WDR, BR, PHOENIX, SR, …) | Freely offered public broadcasts; a private copy for personal use under § 53 UrhG, only for the owner's private Jellyfin server | `direct` |
| `youtube` | Public video search through yt-dlp's `ytsearch25:` (off by default) | Standard YouTube licence ("YouTube (Standard)"); public search results only | `youtube` |
| `librivox` | LibriVox: public-domain audiobooks read by volunteers, through its JSON API | LibriVox releases every recording into the public domain; each hit shows "Public Domain (LibriVox)" | torrent, direct |
| `wikimedia_commons` | Wikimedia Commons: freely licensed video and audio files through the MediaWiki API | Free licences, taken per file from `extmetadata.LicenseShortName` and shown ("Lizenz unbekannt" when the file states none) | `direct` |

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
addresses). Every hit shows the licence from the file's `extmetadata.LicenseShortName` with tags
and entities stripped, or "Lizenz unbekannt".

## The page

`GET /search` is a view of the one page (like `/dashboard`). It shows the query field, the
sources from `GET /api/search/sources` (a source an admin switched off stays visible but greyed
out with the reason) and the hits of every switched-on source. A hit is rendered with
`textContent` only; its source link is shown only when the address is `https` on one of the
source's `allowed_hosts` (and then with `rel="noopener noreferrer"`). A failing source is a
visible warning next to the other sources' hits.

The Download button opens the existing metadata fields (title/year, author/title, ...) prefilled
from the hit's `suggested_metadata`; confirming sends
`{source, item_id, target, metadata}` to `POST /api/search/download`. The browser never sends a
download address. Changes to `static/search.js` keep the CSP (`script-src 'self'`, no inline
code) as it is.

## How a search runs

1. `POST /api/search {query, sources?}`: the query is 2 to 120 printable characters.
2. The service asks every switched-on source in its own thread, each with a 15-second deadline
   (`ytp.search.service`). A source that is slow, down or refusing us becomes a warning; the hits
   of the others are shown anyway.
3. Hits of the same (source, query) are cached for 10 minutes (at most 200 entries, keyed by a
   hash). One search per account runs at a time; a second one answers `429`.

## How to add a source

1. Read the rules above and the checklist below. If the source has no API, or downloading from
   it is not clearly legal, stop here.
2. Write `app/ytp/search/adapters/<name>.py` with a `SourceSpec` (every field filled: name, label,
   homepage, API documentation, legal basis, terms, rate limit, user agent, allowed hosts, kinds,
   default target) and a class with `search(query, limit, deadline)` and
   `resolve(item_id, deadline)` (`ytp.search.base.SourceAdapter`). `resolve()` validates the
   `item_id` again and returns a `DownloadPlan` whose address the server checks against
   `allowed_hosts`. All HTTP goes through the `SafeFetcher` the adapter is given.
3. Register it in `ytp.search.REGISTRY`.
4. Record real answers **once** with a small script under `scripts/dev/` into
   `tests/fixtures/search/<name>/`, including a hostile one (a title with markup, an address on a
   host that is not allowed). CI never uses the network.
5. Write the tests: the fixtures, the rate limit, the hostile fixture, an `item_id` that is
   refused, a `DownloadPlan` on a wrong host that is refused.
6. Add the row to the table above and open the merge request with the checklist filled in.

## Reviewer checklist

Every merge request that adds or changes a source answers each point, in the description:

- [ ] The legal basis is stated in the `SourceSpec` and linked (the source's own terms or
      licence page).
- [ ] The adapter uses the source's API, not its HTML pages (no scraping).
- [ ] The `User-Agent` is honest: it names this project and a way to reach the owner.
- [ ] The rate limit is implemented through the service's token bucket and tested.
- [ ] `allowed_hosts` is minimal: only the hosts downloads really come from.
- [ ] Fixtures are recorded with a script under `scripts/dev/`; no test uses the network.
- [ ] No credentials, no bypassing of access controls (no login, no cookie tricks, no paywall).
- [ ] The licence of every hit is shown, or "Lizenz unbekannt" when the source does not say.
- [ ] There is a test with a hostile fixture (markup in a title, a download on a wrong host).
