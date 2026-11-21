"""The search page's season groups (issue #149), in the node DOM: the episodes of one series and
season form a collapsible group, the group takes its best hit's place, one release per episode is
picked by the group's box, a group grows when more hits arrive, and the dialog is prefilled from the
recognition. The parser is tested in test_search_episodes.py, the grouping function in
test_search_seasons.py."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import grouped_page, release

pytestmark = pytest.mark.unit


def ep_hit(
    number,
    season,
    episodes,
    *,
    source="tpb",
    series="The Show",
    pack=False,
    target="series",
    tag="",
):
    numbers = list(episodes)
    label = f"{series} S{season:02d}" + "".join(f"E{n:02d}" for n in numbers) + tag
    return {
        "source": source,
        "item_id": f"{source}{number:04d}",
        "title": label,
        "kind": "torrent",
        "suggested_target": target,
        "suggested_metadata": {"title": series, "season": [season]},
        "seeders": 10,
        "episode": {
            "series": series,
            "key": series.casefold(),
            "season": season,
            "episodes": numbers,
            "pack": pack,
        },
    }


def plain(number, source="tpb"):
    return {
        "source": source,
        "item_id": f"{source}{number:04d}",
        "title": f"Some Film {number}",
        "kind": "torrent",
        "suggested_target": "movies",
        "suggested_metadata": {"title": f"Some Film {number}", "year": 2020},
    }


def answer(*hits, source="tpb", more=False):
    return {
        "results": list(hits),
        "warnings": [],
        "sources": [source],
        "more": {source: more},
        "capped": {source: False},
        "total": {source: None},
    }


def run(steps, first, *names):
    out = grouped_page(steps, first, *(names or ("tpb",)))
    assert out["errors"] == [], out["errors"]
    return out


SEASON = [
    plain(1),
    ep_hit(2, 1, [3]),
    plain(3),
    ep_hit(4, 1, [1]),
    ep_hit(5, 1, [3], tag=".REPACK"),
    ep_hit(6, 1, [], pack=True),
    ep_hit(7, 1, [2]),
    ep_hit(8, 2, [1], series="Other Show"),
]


@needs_node
def test_the_episodes_of_a_season_form_one_group_and_the_rest_keeps_its_order():
    out = run(
        [
            {"count": ".search-season"},
            {"count": ".search-hit"},
            {"read": ".search-season-name"},
            {"count": ".search-season .search-hit"},
            {"read": ".search-season-pack-head"},
            {"read": ".search-season-toggle"},
        ],
        answer(*SEASON),
    )
    assert out["counts"][".search-season"] == 1
    assert out["counts"][".search-season .search-hit"] == 5  # pack + 4 releases
    # plain rows: the two films and the lone episode of the other show
    assert out["counts"][".search-hit"] - out["counts"][".search-season .search-hit"] == 3
    assert out["reads"][".search-season-name"]["text"] == "The Show · Season 1 · 3 episodes"
    assert out["reads"][".search-season-pack-head"]["text"] == "Complete season"
    assert out["reads"][".search-season-pack-head"]["hidden"] is False
    toggle = out["reads"][".search-season-toggle"]
    assert toggle["attrs"]["aria-expanded"] == "true"
    assert "search-group-toggle" in toggle["cls"], (
        "the section header's text button, no new variant"
    )


@needs_node
def test_the_group_sits_where_its_best_ranked_hit_was_and_a_group_of_one_is_a_plain_row():
    out = run([{"read": "#search-group-tpb-hits"}], answer(*SEASON))
    # film 1, [season group at the place of hit 2], film 3, the other show's lone episode
    assert out["reads"]["#search-group-tpb-hits"]["children"] == 4


@needs_node
def test_the_title_reads_in_german_too():
    out = page_de([{"read": ".search-season-name"}], answer(*SEASON))
    assert out["reads"][".search-season-name"]["text"] == "The Show · Staffel 1 · 3 Folgen"


def page_de(steps, first):
    from tests.unit.test_page_scripts import page, sources_of

    out = page(
        "/search",
        language="de-DE",
        answers={"/api/search/sources": sources_of("tpb"), "POST /api/search": {"__hold": True}},
        steps=[
            {"set": "#search-query", "value": "show"},
            {"submit": "#search-form"},
            release(first),
            *steps,
        ],
    )
    assert out["errors"] == [], out["errors"]
    return out


@needs_node
def test_the_toggle_closes_and_opens_the_group_and_keeps_the_selection():
    out = run(
        [
            {"check": ".search-season-select", "value": True},
            {"fire": ".search-season-select", "type": "change"},
            {"click": ".search-season-toggle"},
            {"read": ".search-season-toggle"},
            {"read": ".search-season-body"},
            {"read": "#search-selection-count"},
            {"click": ".search-season-toggle"},
            {"read": ".search-season-toggle"},
            {"read": ".search-season-body"},
        ],
        answer(*SEASON),
    )
    assert (
        out["reads"][".search-season-toggle"]["attrs"]["aria-expanded"] == "true"
    )  # last read: open again
    assert out["reads"][".search-season-body"]["hidden"] is False
    assert out["reads"]["#search-selection-count"]["text"] == "3 selected"


@needs_node
def test_the_groups_box_selects_one_release_per_episode_and_not_the_pack():
    out = run(
        [
            {"check": ".search-season-select", "value": True},
            {"fire": ".search-season-select", "type": "change"},
            {"read": "#search-selection-count"},
            {"read": "#search-float-download"},
            {"read": ".search-season-select"},
        ],
        answer(*SEASON),
    )
    # episodes 1, 2 and 3: one release each (the first of episode 3, not the repack), no pack
    assert out["reads"]["#search-selection-count"]["text"] == "3 selected"
    assert out["reads"]["#search-float-download"]["text"] == "Download (3)"
    assert out["reads"][".search-season-select"]["checked"] is True


@needs_node
def test_a_single_hit_can_still_be_picked_and_the_box_shows_it_is_mixed():
    out = run(
        [
            {"check": ".search-season-packs .search-select", "value": True},
            {"fire": ".search-season-packs .search-select", "type": "change"},
            {"read": ".search-season-select"},
            {"read": "#search-selection-count"},
        ],
        answer(*SEASON),
    )
    box = out["reads"][".search-season-select"]
    assert box["checked"] is False
    assert out["reads"]["#search-selection-count"]["text"] == "1 selected"


@needs_node
def test_clearing_the_box_deselects_every_hit_of_the_season():
    out = run(
        [
            {"check": ".search-season-select", "value": True},
            {"fire": ".search-season-select", "type": "change"},
            {"check": ".search-season-select", "value": False},
            {"fire": ".search-season-select", "type": "change"},
            {"read": "#search-selection-count"},
        ],
        answer(*SEASON),
    )
    assert out["reads"]["#search-selection-count"]["text"] == "0 selected"


@needs_node
def test_the_box_has_an_accessible_name_with_series_and_season():
    out = run([{"read": ".search-season-select"}], answer(*SEASON))
    assert (
        out["reads"][".search-season-select"]["attrs"]["aria-label"]
        == "Select all episodes of The Show, season 1"
    )


@needs_node
def test_a_group_grows_when_more_hits_arrive_and_keeps_its_selection():
    first = answer(ep_hit(1, 1, [1]), ep_hit(2, 1, [2]), plain(3), more=True)
    more = {
        "results": [ep_hit(10, 1, [3]), ep_hit(11, 1, [4])],
        "more": False,
        "capped": False,
        "total": None,
    }
    out = run(
        [
            {"check": ".search-season-select", "value": True},
            {"fire": ".search-season-select", "type": "change"},
            {"read": ".search-season-name"},
            {"click": "#search-group-tpb-more"},
            {"release": "POST /api/search", "answer": {**more, "sources": ["tpb"]}},
            {"read": ".search-season-name"},
            {"count": ".search-season"},
            {"count": ".search-season .search-hit"},
            {"read": "#search-selection-count"},
            {"read": ".search-season-select"},
        ],
        first,
    )
    assert out["counts"][".search-season"] == 1
    assert out["counts"][".search-season .search-hit"] == 4
    assert out["reads"][".search-season-name"]["text"].endswith("4 episodes")
    # the two picked episodes stay picked; the two new ones are not: the box is mixed, not ticked
    assert out["reads"]["#search-selection-count"]["text"] == "2 selected"
    assert out["reads"][".search-season-select"]["checked"] is False


@needs_node
def test_a_lone_episode_joins_its_group_when_a_second_one_arrives():
    first = answer(ep_hit(1, 1, [1]), plain(2), more=True)
    more = {
        "results": [ep_hit(10, 1, [2])],
        "more": False,
        "capped": False,
        "total": None,
        "sources": ["tpb"],
    }
    out = run(
        [
            {"click": "#search-group-tpb-more"},
            {"release": "POST /api/search", "answer": more},
            {"count": ".search-season"},
            {"read": "#search-group-tpb-hits"},
        ],
        first,
    )
    assert out["counts"][".search-season"] == 1
    assert out["reads"]["#search-group-tpb-hits"]["children"] == 2  # the group and the film


@needs_node
def test_two_sources_never_share_a_group():
    first = {
        "results": [ep_hit(1, 1, [1], source="tpb"), ep_hit(2, 1, [2], source="other")],
        "warnings": [],
        "sources": ["tpb", "other"],
        "more": {"tpb": False, "other": False},
        "capped": {"tpb": False, "other": False},
        "total": {},
    }
    out = run([{"count": ".search-season"}], first, "tpb", "other")
    assert out["counts"][".search-season"] == 0


@needs_node
def test_rows_inside_a_group_drop_the_series_name_and_keep_the_whole_title_as_their_name():
    out = run(
        [
            {"read": ".search-season .search-hit-title"},
            {"read": ".search-season-packs .search-hit-title"},
            {"read": "#search-group-tpb-hits .search-hit-title"},
        ],
        answer(*SEASON),
    )
    first = out["reads"][".search-season .search-hit-title"]
    pack = out["reads"][".search-season-packs .search-hit-title"]
    # the pack row is the first title in the group's body; the episodes follow
    assert pack["text"] == "S01"
    assert pack["attrs"]["aria-label"] == "The Show S01"
    assert pack["attrs"]["title"] == "The Show S01"
    assert first["text"] == "S01"
    # a plain row outside the group keeps its whole title
    assert out["reads"]["#search-group-tpb-hits .search-hit-title"]["text"] == "Some Film 1"


@needs_node
def test_a_title_that_does_not_start_with_the_series_name_is_kept_whole_inside_a_group():
    odd = ep_hit(9, 1, [5], tag="")
    odd["title"] = "[Grp] Completely Different Release S01E05"
    hits = [ep_hit(1, 1, [1]), ep_hit(2, 1, [2]), odd]
    out = run(
        [{"count": ".search-season .search-hit"}, {"read": ".search-season-body"}],
        answer(*hits),
    )
    assert out["counts"][".search-season .search-hit"] == 3
    assert (
        "[Grp] Completely Different Release S01E05" in out["reads"][".search-season-body"]["text"]
    )
    assert "The Show S01E01" not in out["reads"][".search-season-body"]["text"]


@needs_node
def test_a_lone_episode_has_its_whole_title_until_it_joins_a_group_and_gets_it_back_never():
    first = answer(ep_hit(1, 1, [1]), more=True)
    more = {
        "results": [ep_hit(10, 1, [2])],
        "more": False,
        "capped": False,
        "total": None,
        "sources": ["tpb"],
    }
    out = run(
        [
            {"read": "#search-group-tpb-hits .search-hit-title"},
            {"click": "#search-group-tpb-more"},
            {"release": "POST /api/search", "answer": more},
            {"read": ".search-season .search-hit-title"},
        ],
        first,
    )
    # the first read happened before the group existed: the whole title; inside the group: short
    assert out["reads"][".search-season .search-hit-title"]["text"] == "S01E01"


@needs_node
def test_a_podcast_show_row_in_the_list_still_renders_next_to_a_season_group():
    show = {
        "source": "tpb",
        "item_id": "show1",
        "title": "A Podcast",
        "kind": "podcast",
        "suggested_target": "podcast",
        "suggested_metadata": {"title": "A Podcast"},
        "subscribe": "podcast",
        "episodes": True,
    }
    out = run(
        [
            {"count": ".search-hit-show"},
            {"count": ".search-season"},
            {"read": "#search-group-tpb-hits"},
        ],
        answer(show, ep_hit(1, 1, [1]), ep_hit(2, 1, [2])),
    )
    assert out["counts"][".search-hit-show"] == 1
    assert out["counts"][".search-season"] == 1
    assert out["reads"]["#search-group-tpb-hits"]["children"] == 2
