# Recorded answers of the search sources

One folder per source, named like its `SourceSpec.name`. The files are real answers recorded once
with a script under `scripts/dev/` (see docs/search.md); the unit tests of the adapters read them
instead of asking the source. Every source also has a hostile fixture (a nasty title, an address
on a host that is not allowed), so the escaping and the host check are tested without the network.

`mediathekview/episodes.json` holds eleven real hits picked from three recorded answers (the queries
"Folge", "Teil 2" and "Staffel 2 Folge", 2026-11-14): titles that name an episode in the common
ways, and one that only looks like it ("teilen", "2026/27"). They test `episode_numbers()` (#101).
