-- The sources a user ticked in their last search (#159). Additive: one nullable column.
--
-- `accounts.search_sources`: a JSON array of source names, written when a search is submitted and
-- read back with GET /api/search/sources, so the choice follows the user to another browser or
-- device. NULL = the user has not searched yet (nothing is ticked). Names are checked against the
-- registry when read: one that no longer exists, or is switched off, is dropped there. The
-- previous release ignores the column.
ALTER TABLE accounts ADD COLUMN search_sources TEXT NULL;
