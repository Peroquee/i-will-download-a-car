"""The Mediathek page (issue #154, MR B), in the node DOM: "Subscribe to programme" on a search hit
opens its own dialog that asks the server for the count before anything is created, the subscriptions
page lists the programmes with their episodes and settings, and the pure helpers of logic.js. The
server's side is tested in test_mediathek_api.py."""

# ruff: noqa: E501

from __future__ import annotations

import json
import subprocess

import pytest

from tests.helpers.node import NODE, needs_node
from tests.unit.test_page_scripts import STATIC_DIR, page, release, sent_bodies, sources_of

pytestmark = pytest.mark.unit

FIND = {
    "/api/search/sources": sources_of("mtv"),
    "POST /api/search": {"__hold": True},
}

PREVIEW = {
    "item_id": "mtv1",
    "topic": "Tatort",
    "broadcaster": "ARD",
    "broadcasters": [{"name": "ARD", "count": 4}, {"name": "SWR", "count": 2}],
    "count": 4,
    "listed": 4,
    "truncated": False,
    "skipped_by": {},
}


def episode_hit(**extra):
    return {
        "source": "mtv",
        "item_id": "mtv1",
        "title": "Tatort: Folge 1",
        "page_url": "",
        "size_bytes": None,
        "duration_s": 5400,
        "kind": "direct",
        "suggested_target": "series",
        "suggested_metadata": {"title": "Tatort"},
        "subscribe": "mediathek",
        "programme": "Tatort",
        "broadcaster": "ARD",
        "subscribed": False,
        **extra,
    }


def answer(*hits):
    return {
        "results": list(hits),
        "warnings": [],
        "sources": ["mtv"],
        "more": {"mtv": False},
        "capped": {"mtv": False},
        "total": {"mtv": None},
    }


def run(steps, first, answers=None, language="en-US"):
    out = page(
        "/search",
        language=language,
        answers={**FIND, **(answers or {})},
        steps=[
            {"set": "#search-query", "value": "tatort"},
            {"submit": "#search-form"},
            release(first),
            *steps,
        ],
    )
    assert out["errors"] == [], out["errors"]
    return out


SUBSCRIBED = {
    "__status": 201,
    "body": {"id": 7, "topic": "Tatort", "duplicate": False, "other_followers": 0, "candidates": 4},
}


# --- the search row ---------------------------------------------------------------------------------


@needs_node
def test_the_row_offers_subscribe_to_programme_and_the_dialog_counts_before_it_creates_anything():
    out = run(
        [
            {"read": "#search-subscribe-1"},
            {"click": "#search-subscribe-1"},
            {"read": "#mt-dialog"},
            {"read": "#mt-title"},
            {"read": "#mt-programme"},
            {"read": "#mt-question"},
            {"read": "#mt-broadcaster"},
            {"read": "#mt-mode-all-text"},
        ],
        answer(episode_hit()),
        {"POST /api/mediathek/preview": PREVIEW},
    )
    reads = out["reads"]
    assert reads["#search-subscribe-1"]["text"] == "Subscribe to programme"
    assert reads["#mt-dialog"]["open"] is True
    assert reads["#mt-title"]["text"] == "Subscribe to the programme"
    assert reads["#mt-programme"]["text"] == "Tatort"
    assert reads["#mt-question"]["text"] == "4 episodes are available right now."
    assert "Only ARD" in reads["#mt-broadcaster"]["text"]
    assert "All broadcasters (ARD, SWR)" in reads["#mt-broadcaster"]["text"]
    assert reads["#mt-mode-all-text"]["text"] == "Load all (4)"
    # nothing is created by looking
    assert sent_bodies(out, "POST", "/api/mediathek") == []
    assert sent_bodies(out, "POST", "/api/mediathek/preview") == [
        {
            "item_id": "mtv1",
            "any_broadcaster": False,
            "min_minutes": 10,
            "skip_audio_description": True,
            "skip_sign_language": True,
            "skip_extras": True,
            "skip_words": [],
        }
    ]


@needs_node
def test_subscribing_sends_the_hit_id_the_mode_and_the_filters_and_closes_with_the_result():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"check": "#mt-mode-all", "value": True},
            {"set": "#mt-minutes", "value": "20"},
            {"set": "#mt-words", "value": "Interview, Rückblick"},
            {"set": "#mt-quality", "value": "low"},
            {"submit": "#mt-form"},
            {"read": "#mt-dialog"},
            {"read": ".search-subscribed"},
            {"read": ".search-sub-result"},
        ],
        answer(episode_hit()),
        {"POST /api/mediathek/preview": PREVIEW, "POST /api/mediathek": SUBSCRIBED},
    )
    assert out["reads"]["#mt-dialog"]["open"] is False
    assert out["reads"][".search-subscribed"]["text"] == "Subscribed"
    assert (
        "4 episodes that are there are loaded little by little"
        in out["reads"][".search-sub-result"]["text"]
    )
    body = sent_bodies(out, "POST", "/api/mediathek")[0]
    assert body["item_id"] == "mtv1"
    assert body["mode"] == "all"
    assert body["any_broadcaster"] is False
    assert body["min_minutes"] == 20
    assert body["skip_words"] == ["Interview", "Rückblick"]
    assert body["quality"] == "low"
    assert body["poll_minutes"] is None


@needs_node
def test_all_broadcasters_is_sent_and_counted_again():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"check": "#mt-b-any", "value": True},
            {"fire": "#mt-b-any", "type": "change"},
            {"submit": "#mt-form"},
        ],
        answer(episode_hit()),
        {"POST /api/mediathek/preview": PREVIEW, "POST /api/mediathek": SUBSCRIBED},
    )
    assert [b["any_broadcaster"] for b in sent_bodies(out, "POST", "/api/mediathek/preview")] == [
        False,
        True,
    ]
    assert sent_bodies(out, "POST", "/api/mediathek")[0]["any_broadcaster"] is True


@needs_node
def test_a_bad_number_or_too_many_words_stop_before_the_server_is_asked():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"set": "#mt-minutes", "value": "700"},
            {"set": "#mt-words", "value": ",".join(f"w{n}" for n in range(21))},
            {"submit": "#mt-form"},
            {"read": "#mt-minutes-error"},
            {"read": "#mt-words-error"},
            {"read": "#mt-dialog"},
        ],
        answer(episode_hit()),
        {"POST /api/mediathek/preview": PREVIEW},
    )
    assert out["reads"]["#mt-minutes-error"]["text"] == "A number from 0 to 600."
    assert out["reads"]["#mt-words-error"]["text"] == "At most 20 words."
    assert out["reads"]["#mt-dialog"]["open"] is True
    assert sent_bodies(out, "POST", "/api/mediathek") == []


@needs_node
def test_a_failed_subscription_stays_in_the_dialog_with_the_servers_reason():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"submit": "#mt-form"},
            {"read": "#mt-error"},
            {"read": "#mt-dialog"},
            {"read": "#mt-submit"},
        ],
        answer(episode_hit()),
        {
            "POST /api/mediathek/preview": PREVIEW,
            "POST /api/mediathek": {"__status": 502, "body": {"detail": "Mediathek unreachable"}},
        },
    )
    assert (
        out["reads"]["#mt-error"]["text"]
        == "The programme could not be subscribed. Mediathek unreachable"
    )
    assert out["reads"]["#mt-dialog"]["open"] is True
    assert out["reads"]["#mt-submit"]["disabled"] is False


@needs_node
def test_a_failed_count_says_so_and_does_not_block_subscribing():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"read": "#mt-question"},
            {"read": "#mt-submit"},
        ],
        answer(episode_hit()),
        {"POST /api/mediathek/preview": {"__status": 502, "body": {"detail": "busy"}}},
    )
    assert out["reads"]["#mt-question"]["text"] == "The episodes could not be counted. busy"
    assert out["reads"]["#mt-submit"]["disabled"] is False


@needs_node
def test_the_dialog_speaks_german_with_the_german_keys():
    out = run(
        [
            {"click": "#search-subscribe-1"},
            {"read": "#mt-title"},
            {"read": "#mt-question"},
            {"read": "#mt-submit"},
        ],
        answer(episode_hit()),
        {"POST /api/mediathek/preview": PREVIEW},
        language="de-DE",
    )
    assert out["reads"]["#mt-title"]["text"] == "Sendung abonnieren"
    assert out["reads"]["#mt-question"]["text"] == "4 Folgen sind gerade verfügbar."
    assert out["reads"]["#mt-submit"]["text"] == "Abonnieren"


@needs_node
def test_an_episode_in_the_download_dialog_can_open_the_programme_dialog():
    out = run(
        [
            {"click": "#search-download-1"},
            {"click": "#sd0-programme"},
            {"read": "#mt-dialog"},
            {"read": "#mt-title"},
        ],
        answer(episode_hit()),
        {"POST /api/mediathek/preview": PREVIEW},
    )
    assert out["reads"]["#mt-dialog"]["open"] is True
    assert out["reads"]["#mt-title"]["text"] == "Subscribe to the programme"


# --- the subscriptions page -------------------------------------------------------------------------

MT_SUB = {
    "id": 7,
    "topic": "Tatort",
    "broadcaster": "ARD",
    "enabled": True,
    "min_minutes": 10,
    "skip_audio_description": True,
    "skip_sign_language": True,
    "skip_extras": True,
    "skip_words": ["Interview"],
    "quality": "hd",
    "poll_minutes": None,
    "last_checked": "2026-11-26T08:00:00Z",
    "next_check": "2026-11-26T14:00:00Z",
    "episodes": {"queued": 3, "todo": 1, "gone": 2},
    "skipped_by": {"audio_description": 5, "short": 1},
    "kind": "mediathek",
}


def subs_page(steps, language="en-US", answers=None):
    out = page(
        "/#subscriptions",
        language=language,
        answers={"/api/mediathek": {"mediathek": [MT_SUB]}, **(answers or {})},
        steps=steps,
    )
    assert out["errors"] == [], out["errors"]
    return out


@needs_node
def test_a_programme_is_listed_in_its_own_group_with_status_gone_and_skipped_lines():
    out = subs_page(
        [
            {"read": "#subs-mediathek-group"},
            {"read": "#subs-mediathek-list"},
            {"read": "#subs-mediathek-list li"},
            {"read": "#subs-mediathek-list .mt-gone"},
            {"read": "#subs-mediathek-list .mt-episodes summary"},
        ]
    )
    reads = out["reads"]
    assert reads["#subs-mediathek-group"]["hidden"] is False
    assert (
        "sub-row-top" in reads["#subs-mediathek-list li"]["cls"]
    )  # the logo at the top of a tall row
    text = reads["#subs-mediathek-list"]["text"]
    assert "Tatort · ARD" in text
    assert "Left out: audio description 5, too short 1" in text
    assert reads["#subs-mediathek-list .mt-gone"]["text"] == "2 episodes no longer available"
    assert reads["#subs-mediathek-list .mt-episodes summary"]["text"] == "Episodes (6)"


@needs_node
def test_the_group_is_hidden_without_programmes():
    out = subs_page(
        [{"read": "#subs-mediathek-group"}], answers={"/api/mediathek": {"mediathek": []}}
    )
    assert out["reads"]["#subs-mediathek-group"]["hidden"] is True


@needs_node
def test_opening_the_episode_list_fetches_it_once_and_shows_number_title_and_state():
    out = subs_page(
        [
            {"toggle": "#mt-episodes-7"},
            {"read": "#mt-episodes-7"},
        ],
        answers={
            "/api/mediathek/7/episodes": {
                "episodes": [
                    {"title": "Folge 1", "season": 2026, "episode": 1105, "state": "queued"},
                    {"title": "Folge 0", "season": None, "episode": None, "state": "gone"},
                ]
            }
        },
    )
    text = out["reads"]["#mt-episodes-7"]["text"]
    assert "S2026E1105 · Folge 1 · loaded or in the queue" in text
    assert "Folge 0 · no longer available" in text
    assert [item for item in out["fetched"] if item[1] == "/api/mediathek/7/episodes?limit=30"] == [
        ["GET", "/api/mediathek/7/episodes?limit=30"]
    ]


@needs_node
def test_settings_opens_the_dialog_filled_and_saves_with_patch():
    out = subs_page(
        [
            {"click": "#subs-settings-mediathek-7"},
            {"read": "#mt-title"},
            {"read": "#mt-minutes"},
            {"read": "#mt-words"},
            {"read": "#mt-subscribe-part"},
            {"set": "#mt-minutes", "value": "30"},
            {"set": "#mt-interval", "value": "720"},
            {"submit": "#mt-form"},
            {"read": "#mt-dialog"},
        ],
        answers={"PATCH /api/mediathek/7": {"id": 7}},
    )
    reads = out["reads"]
    assert reads["#mt-title"]["text"] == "Programme settings"
    assert reads["#mt-minutes"]["value"] == "10"
    assert reads["#mt-words"]["value"] == "Interview"
    assert reads["#mt-subscribe-part"]["hidden"] is True
    assert reads["#mt-dialog"]["open"] is False
    body = json.loads(
        next(
            i["body"]
            for i in out["sent"]
            if i["method"] == "PATCH" and i["url"] == "/api/mediathek/7"
        )
    )
    assert body["min_minutes"] == 30
    assert body["poll_minutes"] == 720
    assert body["skip_words"] == ["Interview"]


# --- the pure helpers -------------------------------------------------------------------------------


def logic(expression):
    script = (
        "global.window = global; const L = require(process.argv[1]);"
        f"console.log(JSON.stringify({expression}));"
    )
    result = subprocess.run(
        [NODE, "-e", script, str(STATIC_DIR / "logic.js")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@needs_node
def test_words_split_on_comma_and_semicolon_collapse_space_and_drop_repeats():
    assert logic('L.mediathekWords(" a ; B,b ,, c   d ")') == ["a", "B", "c d"]
    assert logic("L.mediathekWords(null)") == []


@needs_node
def test_errors_name_the_number_and_the_words():
    assert logic('L.mediathekErrors({minMinutes: "601", words: ""})') == {
        "minutes": "mt.err_minutes"
    }
    assert logic('L.mediathekErrors({minMinutes: "x", words: ""})') == {"minutes": "mt.err_minutes"}
    assert logic('L.mediathekErrors({minMinutes: "0", words: "' + "x" * 41 + '"})') == {
        "words": "mt.err_words_long"
    }
    assert logic('L.mediathekErrors({minMinutes: "10", words: "a, b"})') == {}


@needs_node
def test_choices_and_body_are_what_the_api_takes():
    choices = logic(
        'L.mediathekChoices({minMinutes: "15", skipExtras: true, words: "x", quality: "low", pollMinutes: "60"})'
    )
    assert choices == {
        "min_minutes": 15,
        "skip_audio_description": False,
        "skip_sign_language": False,
        "skip_extras": True,
        "skip_words": ["x"],
        "quality": "low",
        "poll_minutes": 60,
    }
    body = logic(
        'L.mediathekSubscribeBody({item_id: "i"}, {minMinutes: "10", mode: "all", anyBroadcaster: true})'
    )
    assert body["item_id"] == "i"
    assert body["mode"] == "all"
    assert body["any_broadcaster"] is True
    assert body["poll_minutes"] is None
    assert (
        logic('L.mediathekSubscribeBody({item_id: "i"}, {minMinutes: "10", mode: "weird"}).mode')
        == "new"
    )


@needs_node
def test_question_and_skipped_order():
    assert logic("L.mediathekQuestion({count: 0})") == {"key": "mt.available_none", "vars": {}}
    assert logic("L.mediathekQuestion({count: 1})")["key"] == "mt.available_one"
    assert logic("L.mediathekQuestion({count: 5, listed: 1000, truncated: true})") == {
        "key": "mt.available_more",
        "vars": {"n": 1000},
    }
    assert logic("L.mediathekSkipped({a: 1, b: 3, c: 0})") == [["b", 3], ["a", 1]]


def test_every_reason_and_state_the_server_names_has_a_text_in_both_languages():
    from tests.unit.test_web_ui import HTML, translations
    from ytp.mediathek_match import REASONS
    from ytp.mediathek_subscriptions import EPISODE_STATES

    texts = translations(HTML)
    for lang in ("de", "en"):
        for reason in (r for r in REASONS if r != "before"):
            assert f"mt.reason.{reason}" in texts[lang], (lang, reason)
        for state in (s for s in EPISODE_STATES if s != "skipped"):
            assert f"mt.state.{state}" in texts[lang], (lang, state)


# --- the "load all" panel of a programme row speaks of episodes and the programme ---------------------

FORBIDDEN = {
    "en-US": ("channel", "video", "youtube", "back catalogue"),
    "de-DE": ("kanal", "video", "youtube", "backkatalog"),
}
LOAD_ALL = "#subs-mediathek-list button[data-backcatalog-action=load]"
ROW = "#subs-mediathek-list li"


def row_after(steps, language, sub_extra=None, answers=None):
    sub = {**MT_SUB, **(sub_extra or {})}
    out = subs_page(
        [*steps, {"read": ROW}],
        language=language,
        answers={"/api/mediathek": {"mediathek": [sub]}, **(answers or {})},
    )
    return out["reads"][ROW]["text"]


def assert_about_programmes(text, language):
    lowered = text.lower()
    for word in FORBIDDEN[language]:
        assert word not in lowered, (word, text)


@needs_node
@pytest.mark.parametrize("language", ["en-US", "de-DE"])
def test_the_question_of_load_all_for_a_programme_speaks_of_episodes(language):
    answer = {"count": 3, "listed": 9, "known": 5, "skipped": {"short": 1, "words": 2}}
    text = row_after(
        [{"click": LOAD_ALL}],
        language,
        answers={"POST /api/mediathek/7/backcatalog/preview": answer},
    )
    assert_about_programmes(text, language)
    if language == "en-US":
        assert "3 episodes are not loaded yet" in text
        assert "Not included: 3 episodes the filters leave out and 5 episodes already known" in text
    else:
        assert "3 Folgen sind noch nicht geladen" in text
        assert (
            "Nicht dabei: 3 Folgen, die die Filter auslassen, und 5 bereits bekannte Folgen" in text
        )


@needs_node
@pytest.mark.parametrize("language", ["en-US", "de-DE"])
@pytest.mark.parametrize(
    ("steps", "answers"),
    [
        ([{"click": LOAD_ALL}], {"POST /api/mediathek/7/backcatalog/preview": {"__hold": True}}),
        (
            [{"click": LOAD_ALL}],
            {"POST /api/mediathek/7/backcatalog/preview": {"count": 0, "known": 0}},
        ),
        (
            [{"click": LOAD_ALL}],
            {"POST /api/mediathek/7/backcatalog/preview": {"__status": 502, "body": {}}},
        ),
    ],
    ids=["counting", "nothing", "failed"],
)
def test_counting_nothing_and_failed_speak_of_the_programme(language, steps, answers):
    assert_about_programmes(row_after(steps, language, answers=answers), language)


@needs_node
@pytest.mark.parametrize("language", ["en-US", "de-DE"])
@pytest.mark.parametrize(
    ("status", "reason"),
    [
        ("running", None),
        ("paused", "manual"),
        ("paused", "network"),
        ("paused", "disk"),
        ("paused", "bot_check"),  # no such reason for a programme: shown as a plain pause
        ("done", None),
        ("cancelled", None),
    ],
)
def test_a_run_of_a_programme_row_says_all_episodes(language, status, reason):
    run = {
        "status": status,
        "reason": reason,
        "done": 2,
        "total": 4,
        "failed": 0,
        "paused_until": None,
    }
    text = row_after([], language, sub_extra={"backcatalog": run})
    assert_about_programmes(text, language)
    assert ("All episodes: 2 / 4" if language == "en-US" else "Alle Folgen: 2 / 4") in text


@needs_node
@pytest.mark.parametrize("language", ["en-US", "de-DE"])
def test_cancelling_a_programme_run_asks_with_its_own_words(language):
    run = {
        "status": "running",
        "reason": None,
        "done": 1,
        "total": 4,
        "failed": 0,
        "paused_until": None,
    }
    text = row_after(
        [{"click": "#subs-mediathek-list button[data-backcatalog-action=cancel]"}],
        language,
        sub_extra={"backcatalog": run},
    )
    assert_about_programmes(text, language)
    assert ("waiting episodes are removed" if language == "en-US" else "wartende Folgen") in text
    # and the button before the question has its own label
    before = row_after([], language, sub_extra={"backcatalog": run})
    assert ("Cancel loading" if language == "en-US" else "Laden abbrechen") in before


def test_every_text_of_the_programme_panel_exists_in_both_languages():
    from tests.unit.test_web_ui import HTML, translations

    texts = translations(HTML)
    names = (
        "load", "counting", "ask", "wait", "skipped", "nothing", "failed", "running",
        "paused_manual", "paused_network", "paused_disk", "done", "cancelled", "cancel", "cancel_note",
    )  # fmt: skip
    for lang in ("de", "en"):
        for name in names:
            assert f"subs.bc_{name}_programme" in texts[lang], (lang, name)


# --- the number of the toggle is what the list shows --------------------------------------------------


def episode_rows(n, state="queued"):
    return [
        {"title": f"Folge {i}", "season": None, "episode": None, "state": state, "job_id": None}
        for i in range(n)
    ]


@needs_node
def test_the_number_of_the_toggle_is_queued_plus_waiting_plus_gone_and_the_list_shows_them():
    counts = {"queued": 3, "todo": 1, "gone": 2, "skipped": 9}  # the skipped ones are only counted
    out = subs_page(
        [
            {"toggle": "#mt-episodes-7"},
            {"read": "#mt-episodes-7 summary"},
            {"count": "#mt-episodes-7 li"},
            {"read": "#mt-episodes-7"},
        ],
        answers={"/api/mediathek/7/episodes": {"episodes": episode_rows(6), "counts": counts}},
    )
    assert out["reads"]["#mt-episodes-7 summary"]["text"] == "Episodes (6)"
    assert out["counts"]["#mt-episodes-7 li"] == 6
    assert "Showing the newest" not in out["reads"]["#mt-episodes-7"]["text"]


@needs_node
def test_a_list_that_is_cut_says_how_many_of_how_many_it_shows():
    counts = {"queued": 3, "todo": 1, "gone": 2, "skipped": 0}
    out = subs_page(
        [{"toggle": "#mt-episodes-7"}, {"read": "#mt-episodes-7"}],
        answers={"/api/mediathek/7/episodes": {"episodes": episode_rows(3), "counts": counts}},
    )
    assert "Showing the newest 3 of 6." in out["reads"]["#mt-episodes-7"]["text"]


@needs_node
def test_the_taken_count_of_logic_ignores_what_is_only_counted():
    assert logic("L.mediathekTaken({queued: 3, todo: 1, gone: 2, skipped: 9})") == 6
    assert logic("L.mediathekTaken(null)") == 0
    assert logic("L.mediathekTaken({})") == 0
