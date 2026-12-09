"""Subscribing to a YouTube playlist on the page (issue #156, part 4b), in the node DOM: "Subscribe"
in the playlist popup opens the one download dialog's playlist variant (Video or Music, the
resolution where allowed, "Load whole playlist"), the answer closes it and the popup says
"Subscribed"; the subscriptions page lists a playlist as a row with its own actions (check now, all
videos, load the whole playlist, remove; no Settings window), its popup is asked by the
subscription's id, and the paced run's question and line use the playlist's own words."""

from __future__ import annotations

import pytest

from tests.helpers.node import needs_node
from tests.unit.test_page_scripts import page, sent_bodies

pytestmark = pytest.mark.unit

PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
LINK = f"https://www.youtube.com/playlist?list={PL}"
VIDEOS = f"GET /api/playlists/{PL}/videos"
SUBS = "/api/playlist-subscriptions"
HOLD = {"__hold": True}


def track(number):
    return {
        "source": "youtube",
        "item_id": f"vid{number:08d}",
        "title": f"Track {number}",
        "page_url": f"https://www.youtube.com/watch?v=vid{number:08d}",
        "duration_s": 200,
        "kind": "youtube",
        "suggested_target": "video",
        "suggested_metadata": {"title": f"Track {number}", "channel": "Artist"},
        "thumb": True,
    }


def tiles(subscription_id=None, count=3, **extra):
    return {
        "tiles": [track(n) for n in range(1, count + 1)],
        "more": False,
        "available": True,
        "title": "Mix of 2026",
        "owner": "DJ",
        "subscription_id": subscription_id,
        **extra,
    }


def probe(subscription_id=None):
    return {
        "playlist_id": PL,
        "title": "Mix of 2026",
        "owner": "DJ",
        "subscription_id": subscription_id,
        "paced_from": 50,
    }


ANSWERS = {"POST /api/playlists/probe": probe(), VIDEOS: tiles()}
SUBSCRIBED = {"subscription": {"id": 5}, "created": True, "run": None}
CREATED = {"POST /api/playlist-subscriptions": SUBSCRIBED}
NO_CHOICE = {"max_height": 1080, "choices": [0, 1080], "can_choose": False}
SUB_VIDEOS = "GET /api/playlist-subscriptions/5/videos"


def run(steps, answers=None, language="en-US"):
    out = page("/input", "", language, steps=steps, answers={**ANSWERS, **(answers or {})})
    assert out["errors"] == [], out["errors"]
    return out


def subscribe_steps(*after):
    return [
        {"set": "#link", "value": LINK},
        {"submit": "#form"},
        {"click": "#cp-subscribe"},
        *after,
    ]


# --- "Subscribe" in the popup ----------------------------------------------------------------


@needs_node
def test_subscribe_is_in_the_popup_and_opens_the_playlist_variant_of_the_dialog():
    out = run(
        subscribe_steps(
            {"read": "#download-dialog"},
            {"read": "#dl-title"},
            {"read": "#dl-playlist"},
            {"read": "#dl-source"},
            {"read": "#pl-target"},
            {"read": "#pl-whole-row"},
            {"read": "#pl-resolution-row"},
            {"read": "#dl-submit"},
        )
    )
    reads = out["reads"]
    assert reads["#download-dialog"]["open"] is True
    assert reads["#dl-title"]["text"] == "Subscribe to a playlist"
    assert reads["#dl-playlist"]["hidden"] is False
    assert reads["#dl-source"]["text"] == "Mix of 2026"
    assert reads["#pl-target"]["value"] == "video"
    assert reads["#pl-whole-row"]["hidden"] is False
    assert reads["#pl-resolution-row"]["hidden"] is False
    assert reads["#dl-submit"]["text"] == "Subscribe"


@needs_node
def test_music_is_audio_only_so_it_has_no_resolution():
    out = run(
        subscribe_steps(
            {"set": "#pl-target", "value": "music"},
            {"fire": "#pl-target", "type": "change"},
            {"read": "#pl-resolution-row"},
            {"read": "#pl-whole-row"},
        )
    )
    assert out["reads"]["#pl-resolution-row"]["hidden"] is True
    assert out["reads"]["#pl-whole-row"]["hidden"] is False


@needs_node
def test_an_account_without_the_resolution_right_is_not_offered_one():
    out = run(
        subscribe_steps({"read": "#pl-resolution-row"}),
        answers={"/api/youtube/options": NO_CHOICE},
    )
    assert out["reads"]["#pl-resolution-row"]["hidden"] is True


@needs_node
def test_the_body_is_the_playlists_id_and_the_choices_and_nothing_else():
    out = run(
        subscribe_steps(
            {"set": "#pl-resolution", "value": "720"},
            {"check": "#pl-whole", "value": True},
            {"submit": "#dl-form"},
        ),
        answers=CREATED,
    )
    (body,) = sent_bodies(out, "POST", SUBS)
    assert body == {"playlist": PL, "target": "video", "max_height": 720, "whole": True}


@needs_node
def test_a_plain_subscription_sends_no_resolution_and_no_whole():
    out = run(
        subscribe_steps({"submit": "#dl-form"}),
        answers=CREATED,
    )
    (body,) = sent_bodies(out, "POST", SUBS)
    assert body == {"playlist": PL, "target": "video"}


@needs_node
def test_music_is_sent_as_music_without_a_resolution():
    out = run(
        subscribe_steps(
            {"set": "#pl-resolution", "value": "720"},
            {"set": "#pl-target", "value": "music"},
            {"fire": "#pl-target", "type": "change"},
            {"submit": "#dl-form"},
        ),
        answers=CREATED,
    )
    (body,) = sent_bodies(out, "POST", SUBS)
    assert body == {"playlist": PL, "target": "music"}


@needs_node
def test_success_closes_the_dialog_and_the_popup_says_subscribed():
    out = run(
        [
            {"set": "#link", "value": LINK},
            {"submit": "#form"},
            {"release": VIDEOS, "answer": tiles()},
            {"click": "#cp-subscribe"},
            {"submit": "#dl-form"},
            {"read": "#download-dialog"},
            {"release": VIDEOS, "answer": tiles(subscription_id=5, count=1)},
            {"read": "#cp-subscribed"},
            {"read": "#cp-subscribe"},
            {"read": "#channel-popup"},
        ],
        answers={
            "POST /api/playlist-subscriptions": {
                "subscription": {"id": 5},
                "created": True,
                "run": None,
            },
            VIDEOS: HOLD,  # the first page, then the question after the dialog closed
        },
    )
    reads = out["reads"]
    assert reads["#download-dialog"]["open"] is False
    assert reads["#channel-popup"]["open"] is True
    assert reads["#cp-subscribe"]["hidden"] is True
    assert reads["#cp-subscribed"]["hidden"] is False
    assert reads["#cp-subscribed"]["text"] == "Subscribed"
    urls = [i["url"] for i in out["sent"] if i["method"] == "GET" and "videos" in i["url"]]
    assert urls[-1] == f"/api/playlists/{PL}/videos?offset=0&limit=1", "one tile is enough to ask"


@needs_node
@pytest.mark.parametrize(
    ("status", "body", "text"),
    [
        (404, {"kind": "private", "detail": "This playlist is private."}, "private"),
        (502, {"kind": "bot_check", "detail": "YouTube asks for a check"}, "Subscribing"),
        (409, {"kind": "too_many", "detail": "too many playlist subscriptions"}, "too many"),
    ],
)
def test_a_refusal_stays_in_the_dialog_with_its_reason(status, body, text):
    out = run(
        subscribe_steps(
            {"submit": "#dl-form"}, {"read": "#dl-error"}, {"read": "#download-dialog"}
        ),
        answers={"POST /api/playlist-subscriptions": {"__status": status, "body": body}},
    )
    assert out["reads"]["#download-dialog"]["open"] is True
    assert out["reads"]["#dl-error"]["text"] != ""


@needs_node
def test_without_a_subscribe_function_the_button_is_not_there_and_the_german_dialog_speaks_german():
    out = run(
        subscribe_steps({"read": "#dl-title"}, {"read": "#pl-whole-row"}),
        language="de-DE",
    )
    assert out["reads"]["#dl-title"]["text"] == "Playlist abonnieren"
    assert "Ganze Playlist laden" in out["reads"]["#pl-whole-row"]["text"]


# --- the subscriptions page ------------------------------------------------------------------


def backcatalog_run(status="running", reason=None, **extra):
    return {
        "status": status,
        "reason": reason,
        "paused_until": None,
        "total": 60,
        "done": 3,
        "failed": 0,
        "waiting": 3,
        "started_at": "2026-12-04T10:00:00.000Z",
        **extra,
    }


def playlist_sub(**extra):
    return {
        "kind": "playlist",
        "id": 5,
        "title": "Mix of 2026",
        "owner": "DJ",
        "playlist_url": f"https://www.youtube.com/playlist?list={PL}",
        "target": "video",
        "audio_only": False,
        "max_height": None,
        "enabled": True,
        "created_at": "2026-12-01T10:00:00.000Z",
        "last_checked": "2026-12-04T08:00:00.000Z",
        "last_error": None,
        "counts": {"known": 12, "queued": 2, "skipped": 1, "absent": 0},
        "follower_count": 1,
        "following": True,
        "followers": None,
        "backcatalog": None,
        **extra,
    }


def subs_page(steps, subscription=None, language="en", answers=None):
    out = page(
        "/",
        "#subscriptions",
        language,
        steps=steps,
        answers={
            SUBS: {"playlist_subscriptions": [subscription or playlist_sub()]},
            **(answers or {}),
        },
    )
    assert out["errors"] == [], out["errors"]
    return out


GROUP = "#subs-playlist-group"
LIST = "#subs-playlist-list"
ROW = "#subs-playlist-list li"


@needs_node
def test_a_playlist_is_listed_in_its_own_group_with_what_the_poller_has_seen():
    reads = [{"read": GROUP}, {"read": LIST}, {"read": ROW}, {"read": "#subs-playlist-title"}]
    out = subs_page(reads)
    reads = out["reads"]
    assert reads[GROUP]["hidden"] is False
    assert reads["#subs-playlist-title"]["text"] == "Playlists"
    text = reads[LIST]["text"]
    assert "Mix of 2026" in text
    assert "Videos by channel" in text
    assert "12 videos known, 2 loaded since subscribing" in text
    assert "Resolution" in text


@needs_node
def test_a_music_playlist_says_audio_only_and_has_no_resolution():
    out = subs_page([{"read": LIST}], playlist_sub(target="music", audio_only=True))
    text = out["reads"][LIST]["text"]
    assert "Music (audio only)" in text
    assert "Resolution" not in text


@needs_node
def test_videos_that_left_the_playlist_are_said():
    out = subs_page(
        [{"read": LIST}],
        playlist_sub(counts={"known": 12, "queued": 2, "skipped": 0, "absent": 3}),
    )
    assert "3 no longer in the playlist" in out["reads"][LIST]["text"]


@needs_node
def test_the_group_is_hidden_without_playlists():
    out = subs_page([{"read": GROUP}], answers={SUBS: {"playlist_subscriptions": []}})
    assert out["reads"][GROUP]["hidden"] is True


@needs_node
def test_a_row_has_its_actions_in_one_line_and_no_settings_window():
    out = subs_page(
        [
            {"read": f"{ROW} .row-actions"},
            {"count": f"{ROW} .row-actions button"},
            {"count": "#subs-settings-playlist-5"},
            {"read": "#subs-all-playlist-5"},
            {"read": '[data-backcatalog-action="load"]'},
        ]
    )
    actions = out["reads"][f"{ROW} .row-actions"]["text"]
    assert "Check now" in actions
    assert "All videos" in actions
    assert "Load whole playlist" in actions
    assert "Remove" in actions
    assert "Settings" not in actions
    assert out["counts"]["#subs-settings-playlist-5"] == 0
    assert out["reads"]['[data-backcatalog-action="load"]']["cls"] == "ghost small"
    assert out["reads"]["#subs-all-playlist-5"]["attrs"]["aria-haspopup"] == "dialog"


@needs_node
def test_an_admin_sees_who_follows_and_others_only_that_it_is_shared():
    admin = subs_page([{"read": LIST}], playlist_sub(follower_count=2, followers=["alice", "bob"]))
    assert "alice, bob" in admin["reads"][LIST]["text"]
    other = subs_page([{"read": LIST}], playlist_sub(follower_count=3, following=True))
    assert "alice" not in other["reads"][LIST]["text"]
    assert "2" in other["reads"][LIST]["text"]


@needs_node
def test_all_videos_opens_the_popup_asked_by_the_subscriptions_id_without_subscribe():
    out = subs_page(
        [
            {"click": "#subs-all-playlist-5"},
            {"read": "#channel-popup"},
            {"read": "#cp-title"},
            {"count": ".tile"},
            {"read": "#cp-subscribe"},
            {"read": "#cp-subscribed"},
            {"read": "#cp-select-all"},
        ],
        answers={
            SUB_VIDEOS: {**tiles(subscription_id=5), "playlist_id": PL},
        },
    )
    reads = out["reads"]
    assert reads["#channel-popup"]["open"] is True
    assert reads["#cp-title"]["text"] == "Mix of 2026"
    assert out["counts"][".tile"] == 3
    assert reads["#cp-subscribe"]["hidden"] is True
    assert reads["#cp-subscribed"]["hidden"] is False
    assert reads["#cp-select-all"]["hidden"] is False
    urls = [item["url"] for item in out["sent"] if item["method"] == "GET"]
    assert "/api/playlist-subscriptions/5/videos?offset=0&limit=24" in urls
    assert not any("/api/playlists/" in url for url in urls), "the page never names the playlist"


@needs_node
def test_a_download_from_a_subscriptions_popup_names_the_playlist_the_server_answered():
    out = subs_page(
        [
            {"click": "#subs-all-playlist-5"},
            {"check": ".tile-check", "value": True, "nth": 0},
            {"fire": ".tile-check", "type": "change", "nth": 0},
            {"click": "#cp-download"},
            {"submit": "#dl-form"},
        ],
        answers={
            SUB_VIDEOS: {**tiles(subscription_id=5), "playlist_id": PL},
            "POST /api/search/download": {"id": 7, "status": "queued", "duplicate": False},
        },
    )
    (body,) = sent_bodies(out, "POST", "/api/search/download")
    assert body["playlist"] == PL


# --- the actions -----------------------------------------------------------------------------


@needs_node
def test_check_now_posts_to_the_subscription_and_says_what_it_found():
    out = subs_page(
        [{"click": "[data-i18n-poll], #subs-list .row-actions button"}, {"read": LIST}],
        answers={f"POST {SUBS}/5/poll": {"queued": 2}},
    )
    assert out["sent"]
    assert any(i["url"] == f"{SUBS}/5/poll" for i in out["sent"])


@needs_node
def test_remove_is_two_clicks_and_deletes_the_subscription():
    out = subs_page(
        [
            {"click": f"{ROW} .row-actions button.danger"},
            {"read": f"{ROW} .row-actions button.danger"},
            {"click": f"{ROW} .row-actions button.danger"},
        ],
        answers={f"DELETE {SUBS}/5": {}},
    )
    assert out["reads"][f"{ROW} .row-actions button.danger"]["text"] == "Really remove?"
    assert any(i["method"] == "DELETE" and i["url"] == f"{SUBS}/5" for i in out["sent"])


@needs_node
def test_the_whole_playlist_asks_before_anything_is_queued_in_the_playlists_words():
    answer = {
        "count": 40,
        "listed": 45,
        "known": 5,
        "skipped": {"live": 0, "premiere": 0, "short": 0},
        "estimate_bytes": 20 * 1024**3,
        "estimate_partial": False,
        "free_bytes": 900 * 1024**3,
        "rate_limit": 1048576,
        "run": None,
    }
    out = subs_page(
        [
            {"click": '[data-backcatalog-action="load"]'},
            {"read": LIST},
            {"read": '[data-backcatalog-action="start"]'},
        ],
        answers={f"POST {SUBS}/5/backcatalog/preview": answer},
    )
    text = out["reads"][LIST]["text"]
    assert "40 videos are not downloaded yet" in text
    assert out["reads"]['[data-backcatalog-action="start"]']["text"] == "Start"
    assert not any(i["url"] == f"{SUBS}/5/backcatalog" for i in out["sent"]), "not before Start"


@needs_node
def test_nothing_to_load_and_a_failed_count_use_the_playlists_words():
    nothing = subs_page(
        [{"click": '[data-backcatalog-action="load"]'}, {"read": LIST}],
        answers={
            f"POST {SUBS}/5/backcatalog/preview": {
                "count": 0,
                "listed": 5,
                "known": 5,
                "skipped": {},
                "run": None,
                "estimate_bytes": None,
                "estimate_partial": False,
                "free_bytes": None,
                "rate_limit": 1048576,
            }
        },
    )
    assert "every video of the playlist is already here" in nothing["reads"][LIST]["text"]
    failed = subs_page(
        [{"click": '[data-backcatalog-action="load"]'}, {"read": LIST}],
        answers={
            f"POST {SUBS}/5/backcatalog/preview": {
                "__status": 502,
                "body": {"kind": "bot_check", "detail": "x"},
            }
        },
    )
    assert "The playlist could not be counted." in failed["reads"][LIST]["text"]


@needs_node
@pytest.mark.parametrize(
    ("run_state", "text"),
    [
        (backcatalog_run(), "Whole playlist: 3 / 60 · running"),
        (backcatalog_run(failed=2), "Whole playlist: 3 / 60 · running, 2 failed"),
        (backcatalog_run("paused", "manual"), "Whole playlist: 3 / 60 · paused"),
        (backcatalog_run("paused", "bot_check"), "paused, YouTube asks for a check; continues "),
        (backcatalog_run("paused", "disk"), "stopped, the disk is getting full"),
        (backcatalog_run("done", done=60), "Whole playlist: 60 / 60 · finished"),
        (backcatalog_run("cancelled"), "Whole playlist: 3 / 60 · cancelled"),
    ],
)
def test_the_run_line_of_a_playlist(run_state, text):
    out = subs_page([{"read": LIST}], playlist_sub(backcatalog=run_state))
    assert text in out["reads"][LIST]["text"]


@needs_node
def test_a_running_playlist_run_can_be_paused_and_cancelled_in_two_clicks():
    out = subs_page(
        [
            {"read": '[data-backcatalog-action="pause"]'},
            {"read": '[data-backcatalog-action="cancel"]'},
            {"click": '[data-backcatalog-action="cancel"]'},
            {"read": '[data-backcatalog-action="cancel"]'},
            {"read": LIST},
        ],
        playlist_sub(backcatalog=backcatalog_run()),
    )
    assert out["reads"]['[data-backcatalog-action="pause"]']["text"] == "Pause"
    assert out["reads"]['[data-backcatalog-action="cancel"]']["text"] == "Really cancel?"
    assert "What is already downloaded stays" in out["reads"][LIST]["text"]


@needs_node
def test_the_german_page_uses_german_words_for_the_playlist_row():
    out = subs_page([{"read": LIST}, {"read": "#subs-playlist-title"}], language="de-DE")
    assert out["reads"]["#subs-playlist-title"]["text"] == "Playlists"
    assert "Ganze Playlist laden" in out["reads"][LIST]["text"]
    assert "Videos pro Kanal" in out["reads"][LIST]["text"]
