# ruff: noqa: E501
"""The search through the download dialog (issue #140, step B).

The pure rules in logic.js: how a selection falls into sections (one per kind of download), what a
hit's fields hold (the suggestion, the section's shared values, the hit's own edits, the number the
page assigned) and which hits cannot go yet. The parity test is the most important one: every
request the dialog sends is exactly the body the inline editor and the bulk bar sent before, for
every kind and target. It runs a copy of the OLD merge (`REFERENCE`, taken from search.js before
#140) next to the new code on a table of hits and options and compares the bodies as JSON text."""

from __future__ import annotations

import json
import subprocess

import pytest

from tests.helpers.node import NODE, needs_node
from tests.unit.test_web_ui import STATIC_DIR, run_node

pytestmark = pytest.mark.unit

# The merge of the old search.js (metadataValues, sharedValuesFor, mergedValues, valuesForHit),
# kept here verbatim as the reference the new code must agree with.
REFERENCE = """
function nonEmpty(value) { return String(value == null ? "" : value).trim() !== ""; }
function metadataValues(hit, target) {
  var values = {};
  var suggested = hit.suggested_metadata && typeof hit.suggested_metadata === "object"
    ? hit.suggested_metadata : {};
  L.searchFields(hit, target).forEach(function (field) {
    var key = field[0];
    var value = suggested[key];
    if (value == null && key === "title") value = hit.title;
    if (value == null && key === "channel") value = suggested.channel;
    values[key] = value == null ? "" : String(value);
  });
  return values;
}
function sharedValuesFor(shared, hit, target) {
  var applied = {};
  L.searchFields(hit, target).forEach(function (field) {
    if (nonEmpty(shared[field[0]])) applied[field[0]] = shared[field[0]];
  });
  return applied;
}
function mergedValues(shared, hit, target) {
  var values = metadataValues(hit, target);
  var applied = sharedValuesFor(shared, hit, target);
  Object.keys(applied).forEach(function (key) { values[key] = applied[key]; });
  return values;
}
function valuesForHit(section, hit) {
  var key = L.searchSelectionKey(hit);
  var values = (section.overrides || {})[key] || mergedValues(section.shared || {}, hit, section.target);
  var number = (section.numbers || {})[key];
  if (number && section.target === "series") {
    values = JSON.parse(JSON.stringify(values));
    values.season = number.season;
    values.episode = number.episode;
  }
  return values;
}
"""


def hit(kind, number, target, **suggested):
    return {
        "source": f"{kind}src",
        "item_id": f"{kind}{number}",
        "title": f"{kind} hit {number}",
        "kind": kind,
        "suggested_target": target,
        "suggested_metadata": suggested,
        "published": 1000 + number,
        "magnet": "magnet:?xt=urn:btih:" + "a" * 40 if kind == "torrent" else None,
    }


TORRENT_MOVIE = hit("torrent", 1, "movies", title="Big Movie", year=1999)
TORRENT_SERIES = hit("torrent", 2, "series", title="Show", season=2)
TORRENT_BOOK = hit("torrent", 3, "audiobooks", title="A Book", author="An Author")
TORRENT_MUSIC = hit("torrent", 4, "music", artist="The Band", album="The Album")
DIRECT_MOVIE = hit("direct", 1, "movies", title="Short", year=2010)
DIRECT_EPISODE = hit("direct", 2, "series", title="Die Sendung", season=1, episode=4)
DIRECT_GAP = hit("direct", 3, "series", title="Die Sendung")
DIRECT_MUSIC = hit("direct", 4, "music", artist="Solo", album="Songs")
YT_VIDEO = hit("youtube", 1, "video", title="A Video", channel="A Channel")
YT_MUSIC = hit("youtube", 2, "music", title="A Song", channel="A Channel", album="An Album")

ALL_HITS = [
    TORRENT_MOVIE, TORRENT_SERIES, TORRENT_BOOK, TORRENT_MUSIC, DIRECT_MOVIE, DIRECT_EPISODE,
    DIRECT_GAP, DIRECT_MUSIC, YT_VIDEO, YT_MUSIC,
]  # fmt: skip


def node(expression: str):
    script = (
        f"const L = require({json.dumps(str(STATIC_DIR / 'logic.js'))});\n{REFERENCE}\n"
        f"console.log(JSON.stringify({expression}));"
    )
    result = subprocess.run(
        [NODE, "-e", script], capture_output=True, text=True, timeout=30, check=False
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


# --- the sections ---------------------------------------------------------------------------------


@needs_node
def test_a_selection_falls_into_one_section_per_kind_in_a_fixed_order():
    mixed = [YT_VIDEO, DIRECT_MOVIE, TORRENT_MOVIE, DIRECT_EPISODE, TORRENT_SERIES]
    groups = run_node(f"L.searchDialogGroups({json.dumps(mixed)})")
    assert [g["kind"] for g in groups] == ["torrent", "direct", "youtube"]
    sizes = {g["kind"]: [h["item_id"] for h in g["hits"]] for g in groups}
    assert sizes == {
        "torrent": ["torrent1", "torrent2"],
        "direct": ["direct1", "direct2"],
        "youtube": ["youtube1"],
    }, "the order of the page is kept inside a section"


@needs_node
def test_each_section_offers_the_targets_all_its_hits_can_take_and_starts_with_the_common_suggestion():
    groups = run_node(
        f"L.searchDialogGroups({json.dumps([TORRENT_SERIES, DIRECT_EPISODE, DIRECT_GAP, DIRECT_MOVIE, YT_VIDEO])})"
    )
    by_kind = {g["kind"]: g for g in groups}
    assert by_kind["torrent"]["targets"] == ["movies", "series", "audiobooks", "music"]
    assert by_kind["torrent"]["target"] == "series"
    assert by_kind["direct"]["targets"] == ["movies", "series", "audiobooks", "music", "video"]
    assert by_kind["direct"]["target"] == "series", "two of three direct hits suggest a series"
    assert by_kind["youtube"]["targets"] == ["video", "music"]
    assert by_kind["youtube"]["target"] == "video"


@needs_node
def test_kinds_without_a_common_target_are_no_longer_a_dead_end():
    """The old single shared target needed one target every hit could take: a torrent and a
    YouTube video share only music. Now each kind has its own list (the owner's decision)."""
    mixed = [TORRENT_MOVIE, YT_VIDEO]
    assert run_node(f"L.searchCommonTargets({json.dumps(mixed)})") == ["music"]
    groups = run_node(f"L.searchDialogGroups({json.dumps(mixed)})")
    assert [(g["kind"], g["target"]) for g in groups] == [
        ("torrent", "movies"),
        ("youtube", "video"),
    ]


@needs_node
def test_a_podcast_and_an_episode_are_never_part_of_a_selection_and_nothing_is_nothing():
    show = {"kind": "podcast", "source": "p", "item_id": "1", "suggested_target": "podcast"}
    episode = {"kind": "episode", "source": "p", "item_id": "1:1", "suggested_target": "podcast"}
    assert run_node(f"L.searchDialogGroups({json.dumps([show, episode])})") == []
    assert run_node("L.searchDialogGroups([])") == []
    assert run_node("L.searchDialogGroups(null)") == []


# --- what a hit's fields hold ---------------------------------------------------------------------


@needs_node
def test_a_hits_fields_are_the_suggestion_with_the_title_and_channel_fallbacks():
    bare = {
        "kind": "youtube",
        "source": "y",
        "item_id": "1",
        "title": "Only A Title",
        "suggested_metadata": {"channel": "C"},
    }
    assert run_node(f"L.searchMetadataValues({json.dumps(bare)}, 'video')") == {
        "channel": "C", "title": "Only A Title",
    }  # fmt: skip
    assert run_node(f"L.searchMetadataValues({json.dumps(TORRENT_MOVIE)}, 'movies')") == {
        "title": "Big Movie", "year": "1999",
    }  # fmt: skip
    assert run_node(f"L.searchMetadataValues({json.dumps(TORRENT_MOVIE)}, 'music')") == {
        "artist": "", "album": "",
    }  # fmt: skip


@needs_node
def test_a_shared_value_wins_when_filled_and_an_empty_one_leaves_the_hits_own():
    values = run_node(
        f"L.searchHitValues({json.dumps(TORRENT_MOVIE)}, 'movies', {{year: '2001', title: '   '}}, null, null)"
    )
    assert values == {"title": "Big Movie", "year": "2001"}


@needs_node
def test_a_hits_own_edit_replaces_everything_shared_and_the_page_number_goes_on_top_for_a_series():
    own = {"title": "Mine", "season": "5", "episode": "6"}
    assert (
        run_node(
            f"L.searchHitValues({json.dumps(DIRECT_GAP)}, 'series', {{title: 'Shared'}}, {json.dumps(own)}, null)"
        )
        == own
    )
    numbered = run_node(
        f"L.searchHitValues({json.dumps(DIRECT_GAP)}, 'series', {{}}, {json.dumps(own)}, {{season: 3, episode: 9}})"
    )
    assert (numbered["season"], numbered["episode"]) == (3, 9)
    assert numbered["title"] == "Mine"
    # a number is for a series only: another target ignores it
    movie = run_node(
        f"L.searchHitValues({json.dumps(DIRECT_MOVIE)}, 'movies', {{}}, null, {{season: 3, episode: 9}})"
    )
    assert "episode" not in movie


@needs_node
def test_who_cannot_go_yet_and_why():
    def gap(a_hit, target, values):
        return run_node(
            f"L.searchIncomplete({json.dumps(a_hit)}, {json.dumps(target)}, {json.dumps(values)})"
        )

    complete = {"title": "Die Sendung", "season": "1", "episode": "4"}
    assert gap(DIRECT_EPISODE, "series", complete) is None
    only_episode = {"title": "Die Sendung", "season": "1", "episode": ""}
    assert gap(DIRECT_GAP, "series", only_episode) == {
        "keys": ["episode"], "problem": "search.episode_number", "episode": True,
    }  # fmt: skip
    nothing = {"title": "", "season": "", "episode": ""}
    result = gap(DIRECT_GAP, "series", nothing)
    assert result["keys"] == ["title", "season", "episode"]
    assert result["problem"] == "search.required"
    torrent = gap(TORRENT_SERIES, "series", {"title": "Show", "season": ""})
    assert torrent == {"keys": ["season"], "problem": "search.required", "episode": False}
    assert gap(TORRENT_MOVIE, "movies", {"title": "Big Movie", "year": "1999"}) is None
    # a number the checks refuse is a problem even when nothing is empty
    odd = gap(DIRECT_GAP, "series", {"title": "Die Sendung", "season": "1", "episode": "abc"})
    assert odd == {"keys": [], "problem": "search.episode_number", "episode": True}


# --- the parity of the requests --------------------------------------------------------------------

CASES = [
    # (hit, target, shared, override, number)
    (TORRENT_MOVIE, "movies", {}, None, None),
    (TORRENT_MOVIE, "movies", {"year": "2001"}, None, None),
    (TORRENT_MOVIE, "movies", {"title": "  ", "year": ""}, None, None),
    (TORRENT_MOVIE, "movies", {"title": "Shared Title", "year": "2002"}, None, None),
    (TORRENT_MOVIE, "movies", {"year": "2002"}, {"title": "Own", "year": "1980"}, None),
    (TORRENT_SERIES, "series", {}, None, None),
    (TORRENT_SERIES, "series", {"season": "4"}, None, None),
    (TORRENT_BOOK, "audiobooks", {}, None, None),
    (TORRENT_BOOK, "audiobooks", {"author": "Shared Author"}, None, None),
    (TORRENT_MUSIC, "music", {}, None, None),
    (TORRENT_MUSIC, "music", {"album": "Shared Album"}, None, None),
    (DIRECT_MOVIE, "movies", {}, None, None),
    (DIRECT_MOVIE, "movies", {"year": "1999"}, None, None),
    (DIRECT_MOVIE, "music", {"artist": "A", "album": "B"}, None, None),
    (DIRECT_MOVIE, "video", {}, None, None),
    (DIRECT_EPISODE, "series", {}, None, None),
    (DIRECT_EPISODE, "series", {"title": "Shared Show"}, None, None),
    (DIRECT_EPISODE, "series", {}, None, {"season": 2, "episode": 8}),
    (DIRECT_GAP, "series", {}, {"title": "Die Sendung", "season": "1", "episode": "7"}, None),
    (DIRECT_GAP, "series", {"season": "3"}, None, {"season": 3, "episode": 12}),
    (DIRECT_GAP, "series", {}, {"title": "Die Sendung", "season": "1", "episode": "7"}, {"season": 9, "episode": 9}),
    (DIRECT_MUSIC, "music", {}, None, None),
    (YT_VIDEO, "video", {}, None, None),
    (YT_VIDEO, "video", {"channel": "Other Channel"}, None, None),
    (YT_VIDEO, "music", {}, None, None),
    (YT_MUSIC, "music", {}, None, None),
    (YT_MUSIC, "music", {"album": "Shared Album", "channel": "Shared Channel"}, None, None),
    (YT_MUSIC, "video", {}, None, None),
]  # fmt: skip


@needs_node
@pytest.mark.parametrize("index", range(len(CASES)))
def test_every_request_of_the_dialog_is_byte_for_byte_the_body_the_inline_editor_and_the_bulk_bar_sent(
    index,
):
    a_hit, target, shared, override, number = CASES[index]
    section = {
        "target": target,
        "hits": [a_hit],
        "shared": shared,
        "overrides": {} if override is None else {"__KEY__": override},
        "numbers": {} if number is None else {"__KEY__": number},
    }
    key_js = f"L.searchSelectionKey({json.dumps(a_hit)})"
    expression = f"""(function () {{
      var section = {json.dumps(section)};
      var key = {key_js};
      ["overrides", "numbers"].forEach(function (name) {{
        if (section[name].__KEY__ !== undefined) {{
          section[name][key] = section[name].__KEY__;
          delete section[name].__KEY__;
        }}
      }});
      var hit = section.hits[0];
      var reference = L.searchPayload(hit, section.target, valuesForHit(section, hit));
      var sent = L.searchDialogRequests([section])[0].payload;
      return {{reference: JSON.stringify(reference), sent: JSON.stringify(sent)}};
    }})()"""
    pair = node(expression)
    assert pair["sent"] == pair["reference"]


@needs_node
def test_a_selection_sends_one_request_per_hit_section_by_section_in_the_page_order():
    sections = [
        {"target": "movies", "hits": [TORRENT_MOVIE, TORRENT_SERIES], "shared": {}, "overrides": {}, "numbers": {}},
        {"target": "series", "hits": [DIRECT_EPISODE], "shared": {"title": "Shared Show"}, "overrides": {}, "numbers": {}},
        {"target": "video", "hits": [YT_VIDEO], "shared": {}, "overrides": {}, "numbers": {}},
    ]  # fmt: skip
    requests = run_node(f"L.searchDialogRequests({json.dumps(sections)})")
    assert [(r["hit"]["item_id"], r["target"]) for r in requests] == [
        ("torrent1", "movies"), ("torrent2", "movies"), ("direct2", "series"), ("youtube1", "video"),
    ]  # fmt: skip
    assert requests[2]["payload"] == {
        "source": "directsrc",
        "item_id": "direct2",
        "target": "series",
        "metadata": {"title": "Shared Show", "season": 1, "episode": 4},
    }
    # an empty list sends nothing
    assert run_node("L.searchDialogRequests([])") == []
    assert run_node("L.searchDialogRequests(null)") == []


@needs_node
def test_the_bodies_for_every_kind_are_pinned_literally():
    """The reference above is the old merge; these literals pin the result of it, so a change to
    `searchPayload` itself cannot slip through both sides of the comparison."""
    sections = [
        {"target": "movies", "hits": [TORRENT_MOVIE], "shared": {}, "overrides": {}, "numbers": {}},
        {"target": "music", "hits": [DIRECT_MUSIC], "shared": {}, "overrides": {}, "numbers": {}},
        {"target": "music", "hits": [YT_MUSIC], "shared": {}, "overrides": {}, "numbers": {}},
        {"target": "video", "hits": [YT_VIDEO], "shared": {}, "overrides": {}, "numbers": {}},
    ]  # fmt: skip
    bodies = [r["payload"] for r in run_node(f"L.searchDialogRequests({json.dumps(sections)})")]
    assert bodies == [
        {"source": "torrentsrc", "item_id": "torrent1", "target": "movies", "metadata": {"title": "Big Movie", "year": 1999}},
        {"source": "directsrc", "item_id": "direct4", "target": "music", "metadata": {"artist": "Solo", "album": "Songs"}},
        {"source": "youtubesrc", "item_id": "youtube2", "target": "music", "metadata": {"channel": "A Channel", "title": "A Song", "album": "An Album"}},
        {"source": "youtubesrc", "item_id": "youtube1", "target": "video", "metadata": {"channel": "A Channel", "title": "A Video"}},
    ]  # fmt: skip


# --- the page: the floating button, the sections, the batch -------------------------------------------

from tests.unit.test_page_scripts import (  # noqa: E402
    FIRST_FIFTY,
    grouped_page,
    page,
    page_answer,
    release,
    sent_bodies,
    sources_of,
)

QUEUED = {
    "__status": 201,
    "body": {"id": 7, "type": "direct", "kind": "direct", "target": "movies", "status": "queued"},
}


def mix(kind, number, target, published=None, **suggested):
    found = hit(kind, number, target, **suggested)
    found["source"] = "mix"
    found["item_id"] = f"{kind}{number}"
    if published is not None:
        found["published"] = published
    return found


def mix_answer(*hits):
    return {
        "results": list(hits),
        "warnings": [],
        "sources": ["mix"],
        "more": {"mix": False},
        "capped": {"mix": False},
        "total": {"mix": None},
    }


def mixed_page(hits, steps, **answers):
    out = grouped_page(
        steps, mix_answer(*hits), "mix", **{"POST /api/search/download": QUEUED, **answers}
    )
    assert out["errors"] == [], out["errors"]
    return out


@needs_node
def test_the_floating_button_is_there_only_while_something_is_selected_and_counts_in_both_languages():
    hits = [mix("direct", n, "movies", title=f"Film {n}", year=2000 + n) for n in (1, 2, 3)]
    steps = [
        {"read": "#search-float-download"},
        {"click": "#search-select-all"},
        {"read": "#search-float-download"},
        {"read": "#search"},
        {"click": "#search-select-none"},
        {"read": "#search-float-download"},
        {"read": "#search"},
    ]
    out = mixed_page(hits, steps)
    reads = out["reads"]["#search-float-download"]
    assert reads["hidden"] is True, "after 'none' it is gone again"
    # a read of the same selector is overwritten by the next one: the middle state is read alone
    shown = mixed_page(hits, [*steps[:2], {"read": "#search-float-download"}, {"read": "#search"}])
    assert shown["reads"]["#search-float-download"]["hidden"] is False
    assert shown["reads"]["#search-float-download"]["text"] == "Download (3)"
    assert "has-selection" in shown["reads"]["#search"]["cls"], "the list gets room below for it"
    assert "has-selection" not in out["reads"]["#search"]["cls"]
    start = mixed_page(hits, [{"read": "#search-float-download"}])
    assert start["reads"]["#search-float-download"]["hidden"] is True
    german = page(
        "/search",
        language="de-DE",
        answers={
            "/api/search/sources": sources_of("mix"),
            "POST /api/search": {"__hold": True},
        },
        steps=[
            {"set": "#search-query", "value": "sendung"},
            {"submit": "#search-form"},
            release(mix_answer(*hits)),
            {"click": "#search-select-all"},
            {"read": "#search-float-download"},
        ],
    )
    assert german["reads"]["#search-float-download"]["text"] == "Herunterladen (3)"


@needs_node
def test_a_mixed_selection_has_a_section_per_kind_with_its_own_target_list():
    hits = [
        mix("torrent", 1, "movies", title="Big Movie", year=1999),
        mix("direct", 1, "movies", title="Short", year=2010),
        mix("direct", 2, "series", title="Die Sendung", season=1, episode=4),
        mix("youtube", 1, "video", title="A Video", channel="A Channel"),
    ]
    out = mixed_page(
        hits,
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"count": ".search-dialog-section"},
            {"count": ".search-dialog-target"},
            {"read": "#dl-title"},
            {"read": "#dl-search"},
            {"read": "#sd0-target"},
            {"read": "#sd1-target"},
            {"read": "#sd2-target"},
            {"read": "#dl-submit"},
        ],
    )
    assert out["counts"][".search-dialog-section"] == 3
    assert out["counts"][".search-dialog-target"] == 3
    assert out["reads"]["#dl-title"]["text"] == "Download 4 results"
    text = out["reads"]["#dl-search"]["text"]
    assert "1 torrent" in text
    assert "2 files" in text
    assert "1 YouTube video" in text
    assert out["reads"]["#sd0-target"]["value"] == "movies"
    assert out["reads"]["#sd2-target"]["value"] == "video"
    assert out["reads"]["#dl-submit"]["text"] == "Download (4)"


@needs_node
def test_the_optional_fields_are_shared_once_per_section_and_an_empty_one_keeps_each_hits_own():
    hits = [
        mix("torrent", 1, "movies", title="First", year=1999),
        mix("torrent", 2, "movies", title="Second", year=2005),
    ]
    out = mixed_page(
        hits,
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"count": "#sd0-s-year"},
            {"count": "#sd0-s-title"},
            {"count": "#dl-search input"},
            {"set": "#sd0-s-year", "value": "2001"},
            {"fire": "#sd0-s-year", "type": "input"},
            {"submit": "#dl-form"},
        ],
    )
    assert out["counts"]["#sd0-s-year"] == 1
    assert out["counts"]["#dl-search input"] == 2, "two fields for the section, not two per hit"
    bodies = sent_bodies(out, "POST", "/api/search/download")
    assert [(b["item_id"], b["metadata"]["title"], b["metadata"]["year"]) for b in bodies] == [
        ("torrent1", "First", 2001),
        ("torrent2", "Second", 2001),
    ]


@needs_node
def test_a_hit_that_cannot_go_yet_is_listed_with_only_the_inputs_it_misses_and_blocks_the_send():
    hits = [
        mix("direct", 3, "series", published=100, title="Die Sendung"),
        mix("direct", 2, "series", published=200, title="Die Sendung", season=1, episode=4),
    ]
    out = mixed_page(
        hits,
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"count": ".search-dialog-hit"},
            {"count": ".search-dialog-hit input"},
            {"read": "#dl-search"},
            {"submit": "#dl-form"},
            {"read": "#dl-error"},
            {"read": "#download-dialog"},
        ],
    )
    assert out["counts"][".search-dialog-hit"] == 1, "only the hit without a number"
    assert out["counts"][".search-dialog-hit input"] == 2, (
        "its season and its episode, nothing else"
    )
    assert "1 results still need details" in out["reads"]["#dl-search"]["text"]
    assert "direct hit 3" in out["reads"]["#dl-error"]["text"], "the error names the hit"
    assert out["reads"]["#download-dialog"]["open"] is True
    assert sent_bodies(out, "POST", "/api/search/download") == []
    fixed = mixed_page(
        hits,
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"set": "#sd0-h0-season", "value": "1"},
            {"set": "#sd0-h0-episode", "value": "3"},
            {"fire": "#sd0-h0-season", "type": "input"},
            {"fire": "#sd0-h0-episode", "type": "input"},
            {"submit": "#dl-form"},
        ],
    )
    sent = {b["item_id"]: b["metadata"] for b in sent_bodies(fixed, "POST", "/api/search/download")}
    assert sent == {
        "direct3": {"title": "Die Sendung", "season": 1, "episode": 3},
        "direct2": {"title": "Die Sendung", "season": 1, "episode": 4},
    }


@needs_node
def test_the_batch_shows_its_progress_and_a_failure_keeps_the_dialog_open_with_the_summary():
    hits = [
        mix("direct", n, "movies", published=n, title=f"Film {n}", year=2000 + n) for n in (1, 2, 3)
    ]
    failed = {"__status": 502, "body": {"detail": "source said no"}}
    out = mixed_page(
        hits,
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"submit": "#dl-form"},
            {"read": "#dl-search-progress"},
            {"release": "POST /api/search/download", "answer": QUEUED},
            {"read": "#dl-search-progress"},
            {"release": "POST /api/search/download", "answer": failed},
            {"release": "POST /api/search/download", "answer": QUEUED},
            {"read": "#download-dialog"},
            {"read": "#dl-search-note"},
            {"read": "#dl-search-failed"},
            {"read": "#dl-submit"},
            {"read": "#dl-cancel"},
            {"read": "#search-group-mix-hits"},
            {"read": "#search-bulk-result"},
        ],
        **{"POST /api/search/download": {"__hold": True}},
    )
    progress = out["reads"]["#dl-search-progress"]
    assert progress["text"] == "1 of 3", "the second request is the one running"
    assert out["reads"]["#download-dialog"]["open"] is True, "a failure keeps it open"
    assert out["reads"]["#dl-search-note"]["text"] == "2 queued, 1 failed (source said no)"
    assert "source said no" in out["reads"]["#dl-search-failed"]["text"]
    assert "direct hit 2" in out["reads"]["#dl-search-failed"]["text"]
    assert out["reads"]["#dl-submit"]["text"] == "Done"
    assert out["reads"]["#dl-cancel"]["text"] == "Close"
    rows = out["reads"]["#search-group-mix-hits"]["text"]
    assert rows.count("queued (job #7)") == 2
    assert "source said no" in rows, "every hit has its own result line"
    assert out["reads"]["#search-bulk-result"]["text"] == "2 queued, 1 failed (source said no)"
    closed = mixed_page(
        hits,
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"submit": "#dl-form"},
            {"release": "POST /api/search/download", "answer": QUEUED},
            {"release": "POST /api/search/download", "answer": QUEUED},
            {"release": "POST /api/search/download", "answer": QUEUED},
            {"read": "#download-dialog"},
            {"read": "#search-bulk-result"},
        ],
        **{"POST /api/search/download": {"__hold": True}},
    )
    assert closed["reads"]["#download-dialog"]["open"] is False, "all queued: it closes by itself"
    assert closed["reads"]["#search-bulk-result"]["text"] == "3 queued"


@needs_node
def test_the_selection_counts_over_every_loaded_slice_and_the_dialog_takes_them_all():
    more = page_answer("big", 51, 25, more=False)
    out = grouped_page(
        [
            {"click": "#search-group-big-more"},
            release(more),
            {"click": "#search-select-all"},
            {"read": "#search-float-download"},
            {"click": "#search-float-download"},
            {"read": "#dl-title"},
            {"submit": "#dl-form"},
        ],
        FIRST_FIFTY,
        "big",
        **{"POST /api/search/download": QUEUED},
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#search-float-download"]["text"] == "Download (75)"
    assert out["reads"]["#dl-title"]["text"] == "Download 75 results"
    ids = [b["item_id"] for b in sent_bodies(out, "POST", "/api/search/download")]
    assert len(ids) == 75
    assert len(set(ids)) == 75, "no hit twice"


# --- the look: static checks (the browser measures it in 10_search and the guard in 15_design) -----------

import re  # noqa: E402

from tests.unit.test_web_ui import CSS, HTML, SEARCH_JS  # noqa: E402


def test_the_floating_button_is_fixed_bottom_right_a_normal_primary_button_and_the_list_gets_room():
    rule = re.search(r"\.search-float \{([^}]*)\}", CSS).group(1)
    assert "position: fixed" in rule
    assert "right: 16px" in rule
    assert "bottom: 16px" in rule
    for own in ("min-height", "padding", "font-size", "border-radius"):
        assert own not in rule, (
            f"{own}: no size of its own, it is the primary button (44 px on touch)"
        )
    assert re.search(
        r'<button type="button" id="search-float-download" class="primary search-float"', HTML
    )
    room = re.search(r"\.search\.has-selection \{([^}]*)\}", CSS).group(1)
    assert int(re.search(r"padding-bottom: (\d+)px", room).group(1)) >= 44 + 16 + 8, (
        "it must never cover the last hit or Load more"
    )
    assert 'classList.toggle("has-selection"' in SEARCH_JS


def test_the_duration_badge_is_smaller_on_the_phone_picture_and_the_guard_checks_it_cannot_meet_the_icon():
    start = CSS.index("@media (max-width: 520px) {\n  .search-thumb { width: 128px; }")
    phone = CSS[start : CSS.index("\n}\n", start)]
    badge = re.search(r"\.search-thumb-duration \{([^}]*)\}", phone).group(1)
    assert "font-size: 11px" in badge
    desktop = re.search(r"\.search-thumb-duration \{([^}]*)\}", CSS).group(1)
    assert "right: 0" in desktop
    assert "bottom: 0" in desktop, "the bottom right corner of the picture"
    rules = json.loads((STATIC_DIR.parents[2] / "tests/ui/lib/design_rules.json").read_text())
    assert rules["thumbs"]["badge"] == ".search-thumb-duration"
    assert rules["thumbs"]["icon"] == ".search-thumb-download"
    audit = (STATIC_DIR.parents[2] / "tests/ui/lib/design_audit.js").read_text()
    assert "thumb: the duration badge" in audit
    browser = (STATIC_DIR.parents[2] / "tests/ui/lib/ytpbrowser.py").read_text()
    assert '"thumbs": rules.get("thumbs")' in browser


def test_the_search_dialog_is_wider_than_the_others_but_inside_the_guards_width():
    wide = re.search(r'dialog\.modal\[data-kind="search"\] \{([^}]*)\}', CSS).group(1)
    assert "min(680px" in wide
    rules = json.loads((STATIC_DIR.parents[2] / "tests/ui/lib/design_rules.json").read_text())
    assert rules["dialogs"]["width"][1] >= 680


@needs_node
def test_a_dialog_closed_with_esc_while_the_batch_runs_lets_it_finish_in_the_background():
    hits = [
        mix("direct", n, "movies", published=n, title=f"Film {n}", year=2000 + n) for n in (1, 2)
    ]
    failed = {"__status": 502, "body": {"detail": "source said no"}}
    out = mixed_page(
        hits,
        [
            {"click": "#search-select-all"},
            {"click": "#search-float-download"},
            {"submit": "#dl-form"},
            {"cancel": "#download-dialog"},
            {"release": "POST /api/search/download", "answer": QUEUED},
            {"release": "POST /api/search/download", "answer": failed},
            {"read": "#download-dialog"},
            {"read": "#dl-search-failed"},
            {"read": "#search-bulk-result"},
            {"read": "#search-group-mix-hits"},
            {"read": "#search-float-download"},
            {"count": ".search-dialog-section"},
        ],
        **{"POST /api/search/download": {"__hold": True}},
    )
    assert out["reads"]["#download-dialog"]["open"] is False
    assert out["reads"]["#dl-search-failed"]["hidden"] is True, (
        "nothing of the batch is left in the closed dialog"
    )
    assert out["counts"][".search-dialog-section"] == 0
    assert out["reads"]["#search-bulk-result"]["text"] == "1 queued, 1 failed (source said no)"
    rows = out["reads"]["#search-group-mix-hits"]["text"]
    assert "queued (job #7)" in rows
    assert "source said no" in rows
    assert out["reads"]["#search-float-download"]["disabled"] is False, "the page is usable again"
