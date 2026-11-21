"""The episode parser of the search (issue #149): one table for every form, look-alikes that must
not match, the series key, and which hits get an `episode` field at all."""

from __future__ import annotations

import pytest

from ytp.search.base import SearchResult
from ytp.search.episodes import Episode, clean_series, for_hit, recognise, series_key


def ep(series: str, season: int, *episodes: int, pack: bool = False) -> Episode:
    return Episode(series, series_key(series), season, tuple(episodes), pack)


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        # SxxEyy and its spellings
        ("The.Show.S01E03.1080p.WEB-DL.x264", ep("The Show", 1, 3)),
        ("The Show S01E03", ep("The Show", 1, 3)),
        ("Show s1e3", ep("Show", 1, 3)),
        ("Show S1 E3", ep("Show", 1, 3)),
        ("Show S01.E03", ep("Show", 1, 3)),
        ("Show S01_E03", ep("Show", 1, 3)),
        ("Show S10E115", ep("Show", 10, 115)),
        ("Show S2026E01", ep("Show", 2026, 1)),
        # double episodes and ranges
        ("Show S01E03-E04", ep("Show", 1, 3, 4)),
        ("Show S01E03E04", ep("Show", 1, 3, 4)),
        ("Show.S01E03.E04.GERMAN", ep("Show", 1, 3, 4)),
        ("Show S01E03-04", ep("Show", 1, 3, 4)),
        ("Show S01E03-E05", ep("Show", 1, 3, 4, 5)),
        # NxNN
        ("Show 1x03", ep("Show", 1, 3)),
        ("Show 2x10 HDTV", ep("Show", 2, 10)),
        ("Show.12x105", ep("Show", 12, 105)),
        # words
        ("Show Staffel 1 Folge 3", ep("Show", 1, 3)),
        ("Show Season 1 Episode 3", ep("Show", 1, 3)),
        ("Show Saison 2 Episode 10", ep("Show", 2, 10)),
        ("Show Season 1, Ep 3", ep("Show", 1, 3)),
        ("Show Staffel 4 - Folge 12", ep("Show", 4, 12)),
        # whole seasons
        ("Show S01", ep("Show", 1, pack=True)),
        ("Show.S01.COMPLETE.1080p.BluRay", ep("Show", 1, pack=True)),
        ("Show S01 1080p BluRay x265", ep("Show", 1, pack=True)),
        ("Show Staffel 1", ep("Show", 1, pack=True)),
        ("Show Season 1 Complete", ep("Show", 1, pack=True)),
        ("Show Complete Season 2", ep("Show", 2, pack=True)),
        ("Show Staffel 3 Komplett", ep("Show", 3, pack=True)),
        # the series name
        ("The Show (2019) S01E04 WEB-DL", ep("The Show", 1, 4)),
        ("The Show 2019 S01E04", ep("The Show", 1, 4)),
        ("[Group] The_Show_S01E04", ep("The Show", 1, 4)),
        ("Rick and Morty S05E10 1080p", ep("Rick and Morty", 5, 10)),
        ("Ünïcode Shów S01E02", ep("Ünïcode Shów", 1, 2)),
        ("Show - Name S01E02", ep("Show - Name", 1, 2)),
        ("Show: S01E02", ep("Show", 1, 2)),
        ("S01E02", ep("", 1, 2)),
        ("Staffel 1 Folge 3", ep("", 1, 3)),
    ],
)
def test_the_forms_that_name_a_season_or_an_episode(title, expected):
    assert recognise(title) == expected


@pytest.mark.parametrize(
    "title",
    [
        "Film.2008.1080p.BluRay.x264",
        "Movie 2160p HDR",
        "Film 1920x1080 x264",
        "Film 3840x2160",
        "Movie.S1mple.Life",  # S1 inside a word
        "Gas1 Tales",
        "Episode 1",  # a film called "Episode 1": an episode number needs a season
        "Star Wars Episode 1 The Phantom Menace",
        "Folge 3",
        "Teil 2",
        "The Show E03",
        "Show 5x1",  # one-digit episode: not NxNN
        "Show 1080p",
        "Show 2160p WEB",
        "Show S01E0",  # episode 0 is no episode
        "Show Season",
        "Reasons 12",
        "BS01 Records",  # S01 glued to a letter before it
        "",
        "   ",
        None,
        42,
    ],
)
def test_look_alikes_are_not_episodes(title):
    assert recognise(title) is None


def test_the_first_matching_form_wins_and_an_episode_beats_a_pack_word():
    assert recognise("Show S02E05 Season 2") == ep("Show", 2, 5)
    assert recognise("Show Season 3 S03E01") == ep("Show", 3, 1)


def test_an_absurd_range_is_not_expanded():
    found = recognise("Show S01E01-E99")
    assert found is not None
    assert found.episodes == (1, 99)


def test_season_zero_is_a_season_and_episode_zero_is_not():
    assert recognise("Show S00E01") == ep("Show", 0, 1)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("The Show", "the show"),
        ("Ünïcode Shów", "Unicode Show"),
        ("Marvel's Agents", "Marvels Agents"),
        ("Marvel\u2019s Agents", "Marvels Agents"),
        ("Rick & Morty", "Rick Morty"),
        ("Weiß", "Weiss"),
        ("A.B", "A B"),
    ],
)
def test_the_key_ignores_case_accents_and_punctuation(a, b):
    assert series_key(a) == series_key(b)


def test_different_shows_get_different_keys():
    assert series_key("The Show") != series_key("The Shows")
    assert series_key("") == ""


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [
        ("The.Show.", "The Show"),
        ("The Show (2019) ", "The Show"),
        ("The Show 2019 ", "The Show"),
        ("[Group] The Show ", "The Show"),
        ("The Show - ", "The Show"),
        ("Complete The Show ", "The Show"),
        ("The Show 1080p ", "The Show"),
        ("2012 ", ""),
        ("", ""),
    ],
)
def test_the_series_name_is_the_cleaned_text_before_the_marker(prefix, expected):
    assert clean_series(prefix) == expected


def test_two_releases_of_a_show_get_the_same_key():
    first = recognise("The.Show.S01E03.1080p.WEB-DL.x264-GRP")
    second = recognise("The Show (2019) S01E04 720p HDTV")
    assert first.key == second.key == "the show"


# --- which hits are looked at ----------------------------------------------------------------


@pytest.mark.parametrize("kind", ["torrent", "direct"])
@pytest.mark.parametrize("target", ["series", "movies"])
def test_torrent_and_direct_hits_that_suggest_a_series_or_film_are_recognised(kind, target):
    found = for_hit("Show.S01E03.1080p", kind, target, {})
    assert found == ep("Show", 1, 3)


@pytest.mark.parametrize(
    ("kind", "target"),
    [
        ("youtube", "video"),
        ("video", "video"),
        ("podcast", "podcast"),
        ("direct", "music"),
        ("direct", "audiobooks"),
        ("torrent", "music"),
    ],
)
def test_other_hits_are_never_episodes(kind, target):
    assert for_hit("Show.S01E03.1080p", kind, target, {}) is None


def test_a_series_hits_own_title_is_the_series_name():
    found = for_hit("Folge 5: Wettersturz (S05/E02)", "direct", "series", {"title": "Tatort"})
    assert found == ep("Tatort", 5, 2)
    found = for_hit("The.Show.S01E03", "torrent", "series", {"title": "The Show"})
    assert found.series == "The Show"


def test_a_film_hit_uses_the_parsed_name_not_its_metadata_title():
    found = for_hit("Show.S01E03", "torrent", "movies", {"title": "Something Else"})
    assert found.series == "Show"


def test_the_adapters_season_and_episode_fill_in_when_the_title_says_none():
    # Mediathek: "Folge 3" is season 1 episode 3 in its metadata
    found = for_hit("Folge 3: Der Anfang", "direct", "series", {"title": "Tatort", "episode": 3})
    assert found == ep("Tatort", 1, 3)
    found = for_hit("Folge 7", "direct", "series", {"title": "Tatort", "season": 4, "episode": 7})
    assert found == ep("Tatort", 4, 7)
    # Pirate Bay keeps the season in a list
    found = for_hit("x", "torrent", "series", {"title": "Show", "season": [2], "episode": 5})
    assert found == ep("Show", 2, 5)


@pytest.mark.parametrize("episode", [0, -1, True, "3", None, 10**6])
def test_a_bad_metadata_episode_is_no_episode(episode):
    assert for_hit("Folge", "direct", "series", {"title": "Tatort", "episode": episode}) is None


def test_a_metadata_episode_is_only_used_for_series_hits():
    assert for_hit("Folge 3", "direct", "movies", {"title": "Film", "episode": 3}) is None


def test_a_hit_without_any_name_is_not_grouped():
    assert for_hit("S01E03", "torrent", "movies", {}) is None
    assert for_hit("S01E03", "torrent", "series", {"title": "  "}) is None


def test_a_bad_metadata_season_falls_back_to_one():
    found = for_hit("Folge", "direct", "series", {"title": "T", "episode": 2, "season": "x"})
    assert found.season == 1
    found = for_hit("Folge", "direct", "series", {"title": "T", "episode": 2, "season": True})
    assert found.season == 1


# --- what the page gets ----------------------------------------------------------------------


def result(title, **fields):
    defaults = {
        "source": "piratebay",
        "item_id": "1",
        "kind": "torrent",
        "suggested_target": "series",
    }
    return SearchResult(title=title, **{**defaults, **fields})


def test_the_hit_view_has_an_episode_field_only_for_a_recognised_hit():
    view = result("Show.S01E03-E04.1080p", suggested_metadata={"title": "Show"}).as_dict()
    assert view["episode"] == {
        "series": "Show",
        "key": "show",
        "season": 1,
        "episodes": [3, 4],
        "pack": False,
    }
    assert "episode" not in result("Some.Film.2008.1080p", suggested_target="movies").as_dict()
    assert "episode" not in result("Show S01E03", kind="direct", suggested_target="video").as_dict()


def test_a_pack_has_no_episode_list():
    view = result("Show.S01.COMPLETE", suggested_metadata={"title": "Show"}).as_dict()
    assert view["episode"]["pack"] is True
    assert view["episode"]["episodes"] == []
