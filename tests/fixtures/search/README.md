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

`piratebay/search.json` is the recorded answer for "big buck bunny" (2026-11-14): 22 hits, all for
Blender's freely licensed open movie, so no copyrighted title is committed. `resolve_5316077.json`
is the `t.php` answer for the first hit and `empty.json` is the "No results returned" placeholder;
`hostile.json` is hand-written.
