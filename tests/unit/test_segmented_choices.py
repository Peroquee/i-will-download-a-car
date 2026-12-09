"""The short fixed choices as segmented controls (issue #160): a radio group that behaves like
the select it replaced for the page's scripts (`value`, `disabled`, a `change` on the group), with
a note under the strip that follows the choice and the language. The page's real scripts run in
tests/helpers/page_harness.js."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import page

pytestmark = pytest.mark.unit

HTML = Path("app/ytp/static/index.html").read_text(encoding="utf-8")
GROUPS = {
    # id: (options, has a note under it)
    "yt-target": (["video", "podcast", "music"], True),
    "ch-target": (["video", "podcast"], True),
    "pl-target": (["video", "music"], True),
    "accounts-role": (["user", "admin"], False),
    "sd-mode": (["smart", "fixed"], True),
}


@pytest.mark.parametrize("group", GROUPS)
def test_each_short_choice_is_a_labelled_radio_group_with_two_to_four_options(group):
    options, note = GROUPS[group]
    block = re.search(rf'<div class="segmented" id="{group}".*?\n\s*</div>', HTML, re.S)
    assert block, group
    text = block.group(0)
    assert 'role="radiogroup"' in text
    assert f'aria-labelledby="{group}-label"' in text
    assert "data-choice" in text
    assert re.findall(r'type="radio" name="[\w-]+" id="[\w-]+" value="(\w+)"', text) == options
    assert 2 <= len(options) <= 4, "more than four stays a dropdown (#160)"
    assert f'id="{group}-label"' in HTML, "the group is named by a visible label"
    assert (f'id="{group}-note"' in HTML) is note
    for option in options:  # every radio has its label next to it
        assert f'<label for="{group}-{option}"' in text


def test_the_long_lists_stay_dropdowns():
    for element_id in (
        "yt-resolution",
        "ch-resolution",
        "pl-resolution",
        "sub-settings-resolution",
        "pc-episode",
        "media-type",
    ):
        assert re.search(rf'<select id="{element_id}"', HTML), element_id


@needs_node
def test_the_group_reads_and_sets_like_a_select_and_its_note_follows():
    out = page(
        "/",
        steps=[
            {"read": "#yt-target"},
            {"read": "#yt-target-note"},
            {"set": "#yt-target", "value": "music"},
            {"read": "#yt-target"},
            {"read": "#yt-target-music"},
            {"read": "#yt-target-video"},
            {"read": "#yt-target-note"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    reads = out["reads"]
    assert reads["#yt-target"]["value"] == "music"
    assert reads["#yt-target-music"]["checked"] is True
    assert reads["#yt-target-video"]["checked"] is False
    assert reads["#yt-target-note"]["attrs"]["data-i18n"] == "yt.target_music"
    assert reads["#yt-target-note"]["text"] == "Music (Music folder)"


@needs_node
def test_a_change_reaches_the_listeners_and_an_unknown_value_ticks_nothing():
    out = page(
        "/",
        steps=[
            {"set": "#yt-target", "value": "podcast"},
            {"fire": "#yt-target", "type": "change"},
            {"read": "#yt-target"},
            {"set": "#yt-target", "value": "nonsense"},
            {"read": "#yt-target"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-target"]["value"] == "", (
        "no radio matches: nothing is ticked, like a select without it"
    )


@needs_node
def test_the_role_choice_ticks_one_radio_and_reads_back():
    out = page(
        "/",
        steps=[
            {"set": "#accounts-role", "value": "admin"},
            {"read": "#accounts-role-user"},
            {"read": "#accounts-role-admin"},
            {"read": "#accounts-role"},
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#accounts-role-admin"]["checked"] is True
    assert out["reads"]["#accounts-role-user"]["disabled"] is False
    assert out["reads"]["#accounts-role"]["value"] == "admin"


@needs_node
def test_the_note_is_translated_with_the_page():
    out = page(
        "/",
        language="de-DE",
        steps=[{"read": "#yt-target-note"}, {"read": 'label[for="yt-target-podcast"]'}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-target-note"]["text"] == "Video (Ordner Youtube)"
    assert out["reads"]['label[for="yt-target-podcast"]']["text"] == "Podcast-Folge"
