# Recorded answers of the search sources

One folder per source, named like its `SourceSpec.name`. The files are real answers recorded once
with a script under `scripts/dev/` (see docs/search.md); the unit tests of the adapters read them
instead of asking the source. Every source also has a hostile fixture (a nasty title, an address
on a host that is not allowed), so the escaping and the host check are tested without the network.

`mediathekview/episodes.json` holds eleven real hits picked from three recorded answers (the queries
"Folge", "Teil 2" and "Staffel 2 Folge", 2026-11-14): titles that name an episode in the common
ways, and one that only looks like it ("teilen", "2026/27"). They test `episode_numbers()` (#101).

The `*_page2.json` and `*_last_page.json` files (#102) are real answers for page two (and the last
page) of a query, recorded by hand on 2026-11-14 with one request each and the paging parameters the
adapter sends (`offset`/`size`, `page`/`rows`, `offset`/`limit`, `gsroffset`/`gsrlimit`), at a small
page size where the real answer would be large (LibriVox and Wikimedia: 5). They test the offset in
the request and the adapter's `more` answer. LibriVox's title search only finds a full title or a
`^prefix`, so its page two is the query `^the`.

`mediathekview/programme_numbered.json`, `programme_unnumbered.json` and `programme_signlanguage.json` (#154) are real
answers for a programme (topic plus broadcaster query, newest first, one request each on 2026-11-26): "In aller
Freundschaft" on MDR (titles with `(S26/E18)` numbers, audio-description twins, and a second programme the word search
also returned), "Tatort" on ARD (no numbers, audio-description twins, trailers) and "Markt" on WDR (sign-language
versions). Descriptions are cut to 200 characters. They test the subscription's matching, filters, duplicate rule and
numbering without the network.

`piratebay/search.json` is the recorded answer for "big buck bunny" (2026-11-14): 22 hits, all for
Blender's freely licensed open movie, so no copyrighted title is committed. `resolve_5316077.json`
is the `t.php` answer for the first hit and `empty.json` is the "No results returned" placeholder;
`hostile.json` is hand-written.

`podcastindex/` (#136) is **hand-written**, not recorded: the Podcast Index API needs the owner's
key, which no test (and no developer of this repository) may hold. The files follow the answer
shapes of the documented API (`search/byterm` → `feeds`, `episodes/byfeedid` → `items`) with invented
shows on example hosts. `hostile.json` and `hostile_episodes.json` hold the nasty entries (markup in
a title, `javascript:` and `file:` addresses, a login in an address, wrong types). The owner can
record real answers with `scripts/dev/record_search_podcastindex.py` once the key is set in the
environment (`PODCASTINDEX_API_KEY`, `PODCASTINDEX_API_SECRET`); the recorder never writes the key.

`wikimedia_commons/search_thumbs.json` (#141) is a real answer for "nature filetype:video|audio" with
`iiurlwidth=240` (2026-11-21), cut to three hits without `extmetadata`: two videos whose `thumburl` is on
`thumb.wikimedia.org` and one sound file whose `thumburl` is Commons' generic file-type icon on
`commons.wikimedia.org`. It is the shape the API has today; `search.json` has no `thumburl`.
