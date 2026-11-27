"""SponsorBlock on the pages (issue #152), in the node DOM: the admin's server default with its
categories, the subscription window's own choice, and the choice in the download dialog. The server's
side is in test_sponsorblock_settings.py."""

# ruff: noqa: E501

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import (
    ACCOUNT,
    DEFAULTS,
    OPEN_CHANNEL,
    SUB_WITH_RESOLUTION,
    VIDEO,
    open_dialog,
    page,
    sent_bodies,
    sent_body,
    settings_page,
    submit_dialog,
)

pytestmark = pytest.mark.unit

CATEGORIES = {
    "default": ["sponsor", "selfpromo", "interaction"],
    "optional": ["intro", "outro", "preview", "filler"],
}


def with_sponsorblock(mode="mark", categories=None, custom=False, custom_categories=False):
    """The defaults answer of the server (#152): the mode, the checked categories and their limits."""
    return {
        **DEFAULTS,
        "sponsorblock": mode,
        "sponsorblock_categories": categories or CATEGORIES["default"],
        "custom": {
            **DEFAULTS["custom"],
            "sponsorblock": custom,
            "sponsorblock_categories": custom_categories,
        },
        "limits": {
            **DEFAULTS["limits"],
            "sponsorblock_modes": ["off", "mark", "remove"],
            "sponsorblock_categories": CATEGORIES,
        },
    }


def options(mode="mark", can_choose=True):
    return {
        "max_height": 1080,
        "choices": [0, 2160, 1440, 1080, 720, 480, 360],
        "can_choose": can_choose,
        "sponsorblock": {"mode": mode, "choices": ["off", "mark", "remove"]},
    }


# --- the download dialog ------------------------------------------------------------------------------


@needs_node
def test_the_dialog_offers_the_server_default_first_and_sends_nothing_for_it():
    out = page(
        "/",
        answers={"/api/youtube/options": options("mark")},
        steps=[
            *open_dialog(VIDEO),
            {"read": "#yt-sponsorblock"},
            {"read": "#yt-sponsorblock-row"},
            {"set": "#f-channel", "value": "Blender"},
            {"set": "#f-yt-title", "value": "Big Buck Bunny"},
            *submit_dialog(),
        ],
    )
    assert out["errors"] == [], out["errors"]
    select = out["reads"]["#yt-sponsorblock"]
    assert select["value"] == ""
    assert select["text"].startswith("Server default (Mark (chapters))")
    assert "Off" in select["text"]
    assert "Remove (cut out)" in select["text"]
    assert out["reads"]["#yt-sponsorblock-row"]["hidden"] is False
    body = sent_body(out, "POST", "/api/youtube/download")
    assert "sponsorblock" not in body


@needs_node
@pytest.mark.parametrize("mode", ["off", "mark", "remove"])
def test_a_choice_in_the_dialog_is_sent(mode):
    out = page(
        "/",
        answers={"/api/youtube/options": options("mark")},
        steps=[
            *open_dialog(VIDEO),
            {"set": "#yt-sponsorblock", "value": mode},
            {"set": "#f-channel", "value": "Blender"},
            {"set": "#f-yt-title", "value": "Big Buck Bunny"},
            *submit_dialog(),
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert sent_body(out, "POST", "/api/youtube/download")["sponsorblock"] == mode


@needs_node
def test_the_choice_is_there_for_podcast_audio_and_music_too():
    for target, audio in (("podcast", False), ("podcast", True), ("music", True)):
        steps = [
            *open_dialog(VIDEO),
            {"set": "#yt-target", "value": target},
            {"fire": "#yt-target", "type": "change"},
        ]
        if audio:
            steps += [
                {"check": "#yt-audio", "value": True},
                {"fire": "#yt-audio", "type": "change"},
            ]
        out = page(
            "/",
            answers={"/api/youtube/options": options("mark")},
            steps=[*steps, {"read": "#yt-sponsorblock-row"}],
        )
        assert out["errors"] == [], out["errors"]
        assert out["reads"]["#yt-sponsorblock-row"]["hidden"] is False, (target, audio)


@needs_node
def test_the_server_default_in_the_label_follows_the_server_and_the_language():
    off = page(
        "/",
        answers={"/api/youtube/options": options("off")},
        steps=[*open_dialog(VIDEO), {"read": "#yt-sponsorblock"}],
    )
    assert off["reads"]["#yt-sponsorblock"]["text"].startswith("Server default (Off)")
    german = page(
        "/",
        language="de-DE",
        answers={"/api/youtube/options": options("remove")},
        steps=[*open_dialog(VIDEO), {"read": "#yt-sponsorblock"}],
    )
    assert german["reads"]["#yt-sponsorblock"]["text"].startswith(
        "Server-Standard (Entfernen (herausschneiden))"
    )


@needs_node
def test_without_the_right_the_choice_is_greyed_out_and_nothing_is_sent():
    out = page(
        "/",
        answers={"/api/youtube/options": options("mark", can_choose=False)},
        steps=[
            *open_dialog(VIDEO),
            {"read": "#yt-sponsorblock"},
            {"set": "#f-channel", "value": "Blender"},
            {"set": "#f-yt-title", "value": "Big Buck Bunny"},
            *submit_dialog(),
        ],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-sponsorblock"]["disabled"] is True
    assert "sponsorblock" not in sent_body(out, "POST", "/api/youtube/download")


@needs_node
def test_an_answer_without_sponsorblock_leaves_a_working_dialog():
    """An older server: no `sponsorblock` in the options. The select offers the three modes, the default
    is mark, and nothing breaks."""
    plain = {"max_height": 1080, "choices": [0, 1080], "can_choose": True}
    out = page(
        "/",
        answers={"/api/youtube/options": plain},
        steps=[*open_dialog(VIDEO), {"read": "#yt-sponsorblock"}],
    )
    assert out["errors"] == [], out["errors"]
    assert out["reads"]["#yt-sponsorblock"]["text"].startswith("Server default (Mark (chapters))")


# --- the subscription window --------------------------------------------------------------------------


@needs_node
def test_the_subscription_window_shows_and_saves_its_own_mode():
    out = settings_page(
        [
            {"set": "#sub-settings-sponsorblock", "value": ""},  # (nothing before opening)
            OPEN_CHANNEL,
            {"read": "#sub-settings-sponsorblock"},
            {"read": "#sub-settings-sponsorblock-row"},
            {"set": "#sub-settings-sponsorblock", "value": "remove"},
            {"click": "#sub-settings-save"},
        ],
        answers={
            "/api/youtube/options": options("mark"),
            "/api/settings/defaults": with_sponsorblock("mark"),
        },
    )
    select = out["reads"]["#sub-settings-sponsorblock"]
    assert select["value"] == ""  # this subscription follows the server default
    assert select["text"].startswith("Server default (Mark (chapters))")
    assert out["reads"]["#sub-settings-sponsorblock-row"]["hidden"] is False
    assert sent_bodies(out, "PATCH", "/api/subscriptions/5")[-1]["sponsorblock"] == "remove"


@needs_node
def test_a_subscription_with_its_own_mode_shows_it_and_can_go_back_to_the_default():
    own = {**SUB_WITH_RESOLUTION, "sponsorblock": "off"}
    out = settings_page(
        [
            {"read": "#subs-youtube-list"},
            OPEN_CHANNEL,
            {"read": "#sub-settings-sponsorblock"},
            {"set": "#sub-settings-sponsorblock", "value": ""},
            {"click": "#sub-settings-save"},
        ],
        answers={
            "/api/subscriptions": {"subscriptions": [own]},
            "/api/youtube/options": options("mark"),
        },
    )
    assert "SponsorBlock: Off" in out["reads"]["#subs-youtube-list"]["text"]
    assert out["reads"]["#sub-settings-sponsorblock"]["value"] == "off"
    assert sent_bodies(out, "PATCH", "/api/subscriptions/5")[-1]["sponsorblock"] is None


@needs_node
def test_the_podcast_window_has_no_sponsorblock_row():
    out = settings_page(
        [{"click": "#subs-settings-podcast-3"}, {"read": "#sub-settings-sponsorblock-row"}]
    )
    assert out["reads"]["#sub-settings-sponsorblock-row"]["hidden"] is True


# --- the admin's server default -----------------------------------------------------------------------


@needs_node
def test_the_defaults_panel_shows_the_mode_and_the_categories_and_saves_them():
    served = with_sponsorblock("remove", ["sponsor", "intro"], custom=True, custom_categories=True)
    out = settings_page(
        [
            {"read": "#sd-sponsorblock"},
            {"read": "#sd-sb-categories"},
            {"count": "#sd-sb-categories input"},
            {"read": "#sd-sb-sponsor"},
            {"read": "#sd-sb-selfpromo"},
            {"read": "#sd-sb-intro"},
            {"check": "#sd-sb-selfpromo", "value": True},
            {"check": "#sd-sb-intro", "value": False},
            {"check": "#sd-sb-filler", "value": True},
            {"set": "#sd-sponsorblock", "value": "mark"},
            {"click": "#sd-save"},
            {"read": "#sd-result"},
        ],
        answers={
            "/api/accounts": {"accounts": [ACCOUNT]},
            "/api/settings/defaults": served,
            "PATCH /api/settings/defaults": with_sponsorblock(
                "mark", ["sponsor", "selfpromo", "filler"], custom=True, custom_categories=True
            ),
        },
    )
    reads = out["reads"]
    assert reads["#sd-sponsorblock"]["value"] == "remove"
    assert out["counts"]["#sd-sb-categories input"] == 7
    assert [reads[f"#sd-sb-{name}"]["checked"] for name in ("sponsor", "selfpromo", "intro")] == [
        True,
        False,
        True,
    ]
    texts = reads["#sd-sb-categories"]["text"]
    for label in (
        "Sponsor",
        "Self-promotion",
        "Interaction reminders",
        "Intro (optional)",
        "Outro and credits (optional)",
        "Preview and recap (optional)",
        "Filler tangents (optional)",
    ):
        assert label in texts, label
    body = sent_body(out, "PATCH", "/api/settings/defaults")
    assert body["sponsorblock"] == "mark"
    assert body["sponsorblock_categories"] == [
        "sponsor",
        "selfpromo",
        "filler",
    ]  # in the fixed order
    assert reads["#sd-result"]["text"] == "The server defaults were saved."


@needs_node
def test_the_factory_choice_and_the_default_categories_are_sent_as_null_to_reset_them():
    out = settings_page(
        [
            {"read": "#sd-sponsorblock"},
            {"set": "#sd-sponsorblock", "value": ""},
            {"click": "#sd-save"},
        ],
        answers={
            "/api/accounts": {"accounts": [ACCOUNT]},
            "/api/settings/defaults": with_sponsorblock("mark"),
            "PATCH /api/settings/defaults": with_sponsorblock("mark"),
        },
    )
    assert out["reads"]["#sd-sponsorblock"]["value"] == ""  # not custom: shows the factory setting
    assert "Factory setting (Mark)" in out["reads"]["#sd-sponsorblock"]["text"]
    body = sent_body(out, "PATCH", "/api/settings/defaults")
    assert body["sponsorblock"] is None
    assert (
        body["sponsorblock_categories"] is None
    )  # exactly the three defaults: back to the server's own list


@needs_node
def test_saving_the_default_updates_what_the_dialog_calls_the_server_default():
    out = settings_page(
        [
            {"set": "#sd-sponsorblock", "value": "off"},
            {"click": "#sd-save"},
            {"read": "#sub-settings-sponsorblock"},
            {"read": "#yt-sponsorblock"},
        ],
        answers={
            "/api/accounts": {"accounts": [ACCOUNT]},
            "/api/youtube/options": options("mark"),
            "/api/settings/defaults": with_sponsorblock("mark"),
            "PATCH /api/settings/defaults": with_sponsorblock("off", custom=True),
        },
    )
    assert out["reads"]["#yt-sponsorblock"]["text"].startswith("Server default (Off)")
    assert out["reads"]["#sub-settings-sponsorblock"]["text"].startswith("Server default (Off)")


@needs_node
def test_the_texts_exist_in_german_too():
    out = settings_page(
        [{"read": "#sd-sponsorblock"}, {"read": "#sd-sb-details"}],
        language="de-DE",
        answers={
            "/api/accounts": {"accounts": [ACCOUNT]},
            "/api/settings/defaults": with_sponsorblock("mark"),
        },
    )
    assert "Werkseinstellung (Markieren)" in out["reads"]["#sd-sponsorblock"]["text"]
    assert "Aufforderung zu Likes und Abos" in out["reads"]["#sd-sb-details"]["text"]
