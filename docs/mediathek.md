# Mediathek subscriptions (issue #154)

A programme of the public broadcasters' media libraries ("Tatort", a documentary series) can be
**subscribed**: new episodes are downloaded by themselves and filed as a **series** for Jellyfin.
The programme list is MediathekView's (the search source of #93); nothing else is asked and no
new host is ever added (downloads come only from the source's reviewed host list,
[search.md](search.md)). The legal basis is the one of the source: freely offered programmes, a
private copy under § 53 UrhG on the owner's own server.

This page is the rules and the server side; the API is in `app/ytp/mediathek_api.py`. The pages are
at the end ([The pages](#the-pages)).

## What a subscription is

**Programme (the API's `topic`) + broadcaster (`channel`)**, e.g. "Tatort · ARD". A subscription
without a broadcaster ("any") takes the programme from every broadcaster that offers it.

The API finds a programme by words, so `In aller Freundschaft` also returns `In aller Freundschaft -
Die jungen Ärzte`. An item belongs to a subscription only when its topic **equals** the subscribed
one (case, accents and punctuation ignored) and, if a broadcaster is chosen, its channel equals it.

| Setting | Default | |
|---|---|---|
| `min_minutes` | 10 | shorter items are left out (trailers, clips), 0 = no minimum |
| `skip_audio_description` | on | `Audiodeskription`, `Hörfassung` in the title, or in the video address |
| `skip_sign_language` | on | `Gebärdensprache`, `DGS` in the title, or in the video address |
| `skip_extras` | on | `Trailer`, `Vorschau`, `Teaser`, `Making of` in the title |
| `skip_words` | none | your own words (up to 20, 40 characters each) |
| `quality` | `hd` | `hd` (then normal, then low), `normal` (then low), `low`: never a higher one than chosen |
| `poll_minutes` | `MEDIATHEK_POLL_MINUTES` (360) | 0 = paused, otherwise 60 to 1440 |

Words match as **whole words**, case-insensitive (`Trailer` does not hit `Trailerpark`). `Interview`
and `Clip` are deliberately not in the default lists: they occur in real episode titles, and the
minimum duration already catches clips.

## Only new, or all

When subscribing, `mode` says what to do with what is there already:

* `new` (default): **everything that is listed now is recorded as known** (in one transaction with the
  subscription, so a poll can never see the subscription without it). Only items that appear later are
  downloaded.
* `all`: the items that pass the filters are **loaded as a throttled run**, the same machinery as a
  YouTube channel's back catalogue ([youtube.md](youtube.md), #137): at most three waiting jobs at a time,
  last in the queue, paused and cancelled as a whole, paused while the disk is nearly full. The rest is
  recorded as skipped. A later run for an existing subscription: `POST /api/mediathek/{id}/backcatalog`.

Before subscribing, `POST /api/mediathek/preview` says how many episodes there are, per broadcaster and
after the filters. It reads up to 1000 hits (about 20 requests, up to 20 seconds) and says when there are
more.

## The poll

Every `poll_minutes` (each programme gets its own slightly different interval), and on **Check now**:

* **One request in the common case.** Page 1 (the 50 newest hits) says how many hits the query has. If
  nothing on it is new and the count is the one stored at the last complete look, the poll ends. Otherwise
  (something new, or a changed count: an item can appear with an old broadcast time) it reads on, at most
  1000 hits, or only the newest 200 for a programme with more than 1000 hits.
* **One request per second for the whole app.** Every request goes through the source's token bucket,
  the same one a search uses.
* **Known is never downloaded again.** Every item the subscription has seen has a row (queued, skipped,
  waiting in a run, gone), and a job in **any** state counts: a file you deleted is not downloaded again
  (#138), a failed download is not retried by the poll.
* **Duplicates.** The same episode often appears again (another id, a repeat, an audio-description
  version). An item is a duplicate when an earlier item of the subscription has the same title (version
  suffixes such as `(Audiodeskription)` removed, accents and punctuation ignored) and a duration within a
  minute; without a duration, when it was broadcast on the same day.

## Filing: `Serien/<Sendung>/Season NN/<Sendung> - SNNEMM - <Titel>.mp4`

The API has no season or episode, so the numbers are decided here:

1. **The numbers the title states** (`S01E03`, `S26/E18`, `Staffel 2, Folge 5`, `Folge 3`, `(3/8)`:
   the parser of the search page, #149), unless that season and episode is already taken in this
   subscription by another episode.
2. **Otherwise by the broadcast date**, which never changes: **season = the year, episode = MMDD** in the
   server's time zone. 12 April 2026 is `S2026E0412`, filed in `Season 2026`. Two episodes on one day: the
   second gets the next free number (`E0413`, or the next that is free). A season from 1900 on has a
   four-digit episode number in the file name.

A running count within the year was rejected on purpose: a late-found or repeated episode would renumber
everything after it and rename files Jellyfin already knows. MMDD sorts by date, so Jellyfin shows the
episodes in order, and an assigned number is stored and never changes (a download that is queued again
keeps it).

### The `.nfo` file

Next to every Mediathek episode the app writes `<same name>.nfo` (title, show, season, episode, air date,
the broadcaster's description), which Jellyfin reads for the title and the date. It is built with an XML
serializer (titles and descriptions come from the internet and are never pasted into markup), cleaned of
characters XML cannot hold, written through a temporary name in the same folder with the video's
permissions, and only inside the library. A problem writing it is logged and never fails the download.
Only Mediathek series files get one.

## Episodes that disappear

Media-library items are removed after a while. A download that ends with "not found" (HTTP 404/410) is
marked `gone` (`failure_kind`): it is **never retried**, it does not raise an alert or a push message, and
the subscription counts it ("N no longer available"). A failed download for any other reason is a
failed job like any other; you can try it again from the job list.

## Rights and sharing

Like the YouTube and podcast subscriptions: every account can subscribe; the followers share one
subscription and own its jobs; an admin sees everything and can end it for everybody (`?everyone=1`). If the
MediathekView search source is switched off in the settings, the polls stop with a note.

## Updating: take a backup first

The update rebuilds one table (`backcatalog_runs`, so that a run can belong to a Mediathek subscription
too). Every row and id is kept (tested on a populated copy), but it is the one migration that rewrites a
table in use: **run `make backup` before `./update.sh`.**

## The pages

* **Search:** an episode of a programme has **Subscribe to programme** (next to its download). It opens the
  programme's own dialog (`mediathek.js`, `#mt-dialog`, a `dialog.modal` like the others). The dialog first
  asks the server for the count (`POST /api/mediathek/preview`, a few seconds for a big programme; nothing
  is created by looking) and offers: only this broadcaster or all of them, **Load only new episodes** (the
  default) or **Load all (n)**, and under *Filters and quality* the length, the three switches, own words,
  the quality and the check interval. The same button is in the download dialog of a single episode.
  An episode of a programme you already follow shows **Subscribed**.
* **Subscriptions:** a group **Mediathek programmes** next to YouTube and Podcasts, with the same
  buttons (Check now, Settings, Remove, back catalogue). A row says when it was last checked and when the
  next check is, how many episodes are no longer available, and which filter left out how many items. The
  list **Episodes (n)** opens on demand (`GET /api/mediathek/{id}/episodes`, newest first, only what was
  taken). Settings opens the same dialog with the filters of the programme.
* No address of an episode ever reaches the page: the hit is named by its id, the server finds its
  programme again (`programme_of`).

## What is tested

| What | Test |
|---|---|
| Matching, filters (whole words), duplicates, numbering, the `.nfo` (hostile titles) | `tests/unit/test_mediathek_match.py` |
| The listing and the recorded real answers | `tests/unit/test_mediathek_programme.py`, `tests/fixtures/search/mediathekview/programme_*.json` |
| Subscribe, baseline, the poll (only new, known skipped, deleted not redone, rate limit) | `tests/unit/test_mediathek_poller.py` |
| The throttled run, expiry, `sweep_orphans` | `tests/unit/test_mediathek_runs.py` |
| The migration on a populated database | `tests/unit/test_mediathek_migration.py` |
| The routes and their rights | `tests/unit/test_mediathek_api.py` |
| The dialog, the group, the episode list, the helpers of `logic.js` (node) | `tests/unit/test_mediathek_page.py` |
| The page in a real browser, on a phone too; the design guard's screens | `tests/ui/robot/22_mediathek.robot`, `tests/ui/robot/15_design.robot` |
| The real API for one small programme | `tests/system/test_c154_mediathek_subscription.py` (opt-in) |
