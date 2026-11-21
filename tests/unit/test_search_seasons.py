# ruff: noqa: E501
"""The pure rules of the season groups (issue #149) in logic.js: how one source's hits fall into
plain rows and seasons, where a group sits, how its rows are ordered, which releases "select the
season" picks, and what the download dialog is prefilled with. The page itself is in
test_search_seasons_page.py, the parser in test_search_episodes.py."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_web_ui import run_node

pytestmark = pytest.mark.unit


def h(item, key=None, season=1, episodes=(), pack=False, series="Show"):
    hit = {"source": "s", "item_id": item, "title": item, "kind": "torrent"}
    if key is not None:
        hit["episode"] = {
            "key": key,
            "series": series,
            "season": season,
            "episodes": list(episodes),
            "pack": pack,
        }
    return hit


def js(value) -> str:
    import json

    return json.dumps(value)


def rows_of(hits):
    return run_node(f"L.searchSeasons({js(hits)})")


def picks(hits, index=0):
    return run_node(
        f"L.searchSeasonPick(L.searchSeasons({js(hits)})[{index}]).map(function (x) {{ return x.item_id; }})"
    )


@needs_node
def test_hits_without_an_episode_keep_their_order_and_are_plain_rows():
    hits = [h("a"), h("b"), h("c")]
    assert [r["hit"]["item_id"] for r in rows_of(hits)] == ["a", "b", "c"]


@needs_node
def test_two_episodes_of_one_season_form_a_group_at_the_place_of_the_first():
    rows = rows_of([h("a"), h("b", "show", 1, [2]), h("c"), h("d", "show", 1, [1]), h("e")])
    assert [r["type"] for r in rows] == ["hit", "season", "hit", "hit"]
    season = rows[1]
    assert [x["item_id"] for x in season["hits"]] == ["d", "b"], "by episode number"
    assert season["count"] == 2
    assert (season["series"], season["season"]) == ("Show", 1)


@needs_node
def test_a_group_of_one_is_a_plain_row():
    rows = rows_of([h("a", "show", 1, [1]), h("b", "other", 1, [1])])
    assert [r["type"] for r in rows] == ["hit", "hit"]


@needs_node
def test_another_season_or_series_is_another_group():
    rows = rows_of(
        [
            h("a", "show", 1, [1]),
            h("b", "show", 2, [1]),
            h("c", "show", 1, [2]),
            h("d", "show", 2, [2]),
            h("e", "x", 1, [1]),
        ]
    )
    assert [(r["type"], r.get("season")) for r in rows] == [
        ("season", 1),
        ("season", 2),
        ("hit", None),
    ]


@needs_node
def test_releases_of_one_episode_stay_together_in_the_sources_order():
    rows = rows_of(
        [
            h("e3a", "show", 1, [3]),
            h("e1", "show", 1, [1]),
            h("e3b", "show", 1, [3]),
            h("e2", "show", 1, [2]),
            h("e3c", "show", 1, [3]),
        ]
    )
    season = rows[0]
    assert [x["item_id"] for x in season["hits"]] == ["e1", "e2", "e3a", "e3b", "e3c"]
    assert season["count"] == 3, "three episodes, five releases"


@needs_node
def test_the_pack_comes_first_and_is_not_an_episode():
    rows = rows_of(
        [h("e1", "show", 1, [1]), h("pack", "show", 1, [], pack=True), h("e2", "show", 1, [2])]
    )
    season = rows[0]
    assert [x["item_id"] for x in season["hits"]] == ["pack", "e1", "e2"]
    assert [x["item_id"] for x in season["packs"]] == ["pack"]
    assert season["count"] == 2


@needs_node
def test_a_pack_and_one_episode_make_a_group():
    rows = rows_of([h("pack", "show", 1, [], pack=True), h("e1", "show", 1, [1])])
    assert rows[0]["type"] == "season"
    assert rows[0]["count"] == 1


@needs_node
def test_a_double_episode_counts_both_numbers():
    rows = rows_of([h("d", "show", 1, [3, 4]), h("e", "show", 1, [5])])
    assert rows[0]["count"] == 3


@needs_node
def test_a_broken_episode_field_makes_a_plain_row():
    bad = [
        {
            "source": "s",
            "item_id": "x1",
            "episode": {"key": "", "season": 1, "episodes": [1], "pack": False},
        },
        {
            "source": "s",
            "item_id": "x2",
            "episode": {"key": "k", "season": -1, "episodes": [1], "pack": False},
        },
        {
            "source": "s",
            "item_id": "x3",
            "episode": {"key": "k", "season": 1, "episodes": [], "pack": False},
        },
        {"source": "s", "item_id": "x4", "episode": {"key": "k", "season": "1", "episodes": [1]}},
        {"source": "s", "item_id": "x5", "episode": "nope"},
        {"source": "s", "item_id": "x6", "episode": None},
        None,
    ]
    rows = rows_of(bad)
    assert [r["type"] for r in rows] == ["hit"] * 7


@needs_node
def test_the_series_name_is_the_first_hits():
    rows = rows_of(
        [h("a", "show", 1, [1], series="The Show"), h("b", "show", 1, [2], series="The  Show 2019")]
    )
    assert rows[0]["series"] == "The Show"


@needs_node
def test_the_same_input_gives_the_same_rows():
    hits = [h("a", "show", 1, [2]), h("b"), h("c", "show", 1, [1])]
    assert rows_of(hits) == rows_of(hits)


@needs_node
def test_a_group_grows_with_every_page_and_keeps_its_place():
    first = [h("a"), h("b", "show", 1, [4]), h("c", "show", 1, [2])]
    more = [*first, h("d", "show", 1, [1]), h("e"), h("f", "show", 1, [3])]
    one = rows_of(first)
    two = rows_of(more)
    assert [r["type"] for r in one] == ["hit", "season"]
    assert [r["type"] for r in two] == ["hit", "season", "hit"]
    assert [x["item_id"] for x in two[1]["hits"]] == ["d", "c", "f", "b"]


# --- select the season -------------------------------------------------------------------------


@needs_node
def test_select_the_season_picks_the_first_release_of_every_episode():
    hits = [
        h("e2a", "show", 1, [2]),
        h("e1a", "show", 1, [1]),
        h("e2b", "show", 1, [2]),
        h("e1b", "show", 1, [1]),
    ]
    assert picks(hits) == ["e1a", "e2a"]


@needs_node
def test_select_the_season_leaves_the_pack_out():
    hits = [h("pack", "show", 1, [], pack=True), h("e1", "show", 1, [1]), h("e2", "show", 1, [2])]
    assert picks(hits) == ["e1", "e2"]


@needs_node
def test_a_double_episode_is_not_picked_beside_its_single_episodes():
    hits = [
        h("e3", "show", 1, [3]),
        h("d34", "show", 1, [3, 4]),
        h("e4", "show", 1, [4]),
        h("e1", "show", 1, [1]),
    ]
    assert picks(hits) == ["e1", "e3", "e4"]


@needs_node
def test_a_double_episode_that_is_the_only_release_is_picked_once():
    hits = [h("d34", "show", 1, [3, 4]), h("e5", "show", 1, [5])]
    assert picks(hits) == ["d34", "e5"]


@needs_node
def test_nothing_to_pick_in_a_season_of_packs_and_a_missing_season():
    assert run_node("L.searchSeasonPick(null)") == []
    assert run_node("L.searchSeasonPick({})") == []


# --- the dialog is prefilled from the recognition -------------------------------------------------


def values(hit, target="series"):
    return run_node(f"L.searchMetadataValues({js(hit)}, {js(target)})")


@needs_node
def test_a_direct_episode_without_numbers_gets_its_season_and_episode_from_the_recognition():
    hit = {
        "source": "ia",
        "item_id": "1",
        "title": "Show S02E05",
        "kind": "direct",
        "suggested_target": "series",
        "suggested_metadata": {"title": "Show"},
        "episode": {"key": "show", "series": "Show", "season": 2, "episodes": [5], "pack": False},
    }
    assert values(hit) == {"title": "Show", "season": "2", "episode": "5"}


@needs_node
def test_the_sources_own_values_win_over_the_recognition():
    hit = {
        "source": "mv",
        "item_id": "1",
        "title": "Folge 4",
        "kind": "direct",
        "suggested_target": "series",
        "suggested_metadata": {"title": "Tatort", "season": 3, "episode": 4},
        "episode": {
            "key": "tatort",
            "series": "Tatort",
            "season": 1,
            "episodes": [9],
            "pack": False,
        },
    }
    assert values(hit) == {"title": "Tatort", "season": "3", "episode": "4"}


@needs_node
def test_a_torrent_season_pack_leaves_the_episode_empty():
    hit = {
        "source": "tpb",
        "item_id": "1",
        "title": "Show.S01.COMPLETE",
        "kind": "torrent",
        "suggested_target": "series",
        "suggested_metadata": {},
        "episode": {"key": "show", "series": "Show", "season": 1, "episodes": [], "pack": True},
    }
    result = values(hit)
    assert result["season"] == "1"
    assert result["episode"] == ""
    assert result["title"] == "Show"


@needs_node
def test_a_double_episode_fills_the_first_number():
    hit = {
        "source": "ia",
        "item_id": "1",
        "title": "Show S01E03E04",
        "kind": "direct",
        "suggested_target": "series",
        "suggested_metadata": {},
        "episode": {
            "key": "show",
            "series": "Show",
            "season": 1,
            "episodes": [3, 4],
            "pack": False,
        },
    }
    assert values(hit)["episode"] == "3"


@needs_node
def test_other_targets_and_hits_without_a_recognition_are_unchanged():
    movie = {
        "source": "tpb",
        "item_id": "1",
        "title": "Some Film",
        "kind": "torrent",
        "suggested_target": "movies",
        "suggested_metadata": {"title": "Some Film", "year": 2020},
    }
    assert values(movie, "movies") == {"title": "Some Film", "year": "2020"}
    recognised = {
        **movie,
        "episode": {"key": "x", "series": "X", "season": 1, "episodes": [1], "pack": False},
    }
    assert values(recognised, "movies") == {"title": "Some Film", "year": "2020"}


# --- the row title inside a group ----------------------------------------------------------------


@needs_node
@pytest.mark.parametrize(
    ("title", "series", "expected"),
    [
        ("Die Serie S01E02 HD", "Die Serie", "S01E02 HD"),
        ("Die.Serie.S01E02.HD", "Die Serie", "S01E02.HD"),
        ("die serie - S01E02", "Die Serie", "S01E02"),
        ("Die_Serie_S01E02", "Die Serie", "S01E02"),
        ("Marvel's Agents S02E01", "Marvel's Agents", "S02E01"),
        ("The Show (2019) S01E02", "The Show", "(2019) S01E02"),
        # no match: kept whole
        ("Show S01E02", "Other", "Show S01E02"),
        ("[Grp] Die Serie S01E02", "Die Serie", "[Grp] Die Serie S01E02"),
        ("Die Serie S01E02", "", "Die Serie S01E02"),
        ("Die Serie S01E02", None, "Die Serie S01E02"),
        ("Die Serie", "Die Serie", "Die Serie"),  # nothing would be left
        (
            "Die Seriennamen S01E02",
            "Die Serie",
            "Die Seriennamen S01E02",
        ),  # a longer word, not the name
        (
            "A.B S01E02",
            "A (B)",
            "A.B S01E02",
        ),  # special characters in the name never break the match
        ("", "Die Serie", ""),
    ],
)
def test_the_row_title_inside_a_group_drops_only_a_leading_series_name(title, series, expected):
    assert run_node(f"L.searchSeasonRowTitle({js(title)}, {js(series)})") == expected
