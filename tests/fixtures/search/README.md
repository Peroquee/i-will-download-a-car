# Recorded answers of the search sources

One folder per source, named like its `SourceSpec.name`. The files are real answers recorded once
with a script under `scripts/dev/` (see docs/search.md); the unit tests of the adapters read them
instead of asking the source. Every source also has a hostile fixture (a nasty title, an address
on a host that is not allowed), so the escaping and the host check are tested without the network.
